"""Create the demo doctors - one or two per department - so a fresh install can be used at once.

    python scripts/seed_doctors.py              # create whoever is missing, append their logins to .creds
    python scripts/seed_doctors.py --dry-run    # show what would be created, write nothing

Run from `backend/` with the venv active, OpenEMR + Keycloak up, and `backend/.env` complete
(OPENEMR_MYSQL_*, KEYCLOAK_ADMIN_CLIENT_SECRET). Each doctor goes through exactly the path Admin >
Doctors > Add doctor uses (services/doctor_onboarding_service.create): a real OpenEMR practitioner with
a synthetic NPI and the department's specialty, dated office hours, and a Keycloak `clinician` login
with `clinic_id` and `hms_username`. Nothing CareFlow-side is faked and no patient or case is created.

Safe to rerun: a doctor whose username already exists is skipped. Every created login gets its own
random password, printed once and appended to the repo-root `.creds` file (gitignored). Synthetic
test data only - never run this against an OpenEMR holding real records.
"""

from __future__ import annotations

import argparse
import secrets
import string
import sys
import uuid
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.core.errors import DomainError  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.integrations.hms.openemr import provisioning  # noqa: E402
from app.integrations.keycloak import admin_client  # noqa: E402
from app.schemas.requests import NewDoctorRequest  # noqa: E402
from app.security import CurrentPrincipal  # noqa: E402
from app.services import doctor_onboarding_service as onboarding  # noqa: E402

CREDS = Path(__file__).resolve().parents[2] / ".creds"

# (username, first, last, department_id). Two in General Medicine, where most visits land, so the
# earliest-free assignment and the patient's choice of doctor both show; one everywhere else.
ROSTER = [
    ("dr.asha.rao", "Asha", "Rao", "general_medicine"),
    ("dr.vikram.mehta", "Vikram", "Mehta", "general_medicine"),
    ("dr.neha.kapoor", "Neha", "Kapoor", "cardiology"),
    ("dr.arjun.iyer", "Arjun", "Iyer", "pulmonology"),
    ("dr.rohan.das", "Rohan", "Das", "orthopedics"),
    ("dr.meera.nair", "Meera", "Nair", "dermatology"),
    ("dr.kabir.singh", "Kabir", "Singh", "ent"),
]
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat"]
RANGES = [("09:00", "13:00"), ("14:00", "18:00")]
WEEKS = 8


def _password() -> str:
    """Passes OpenEMR's secure-password rule and Keycloak's: upper, lower, digit, symbol, 14 long."""
    body = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(10))
    return f"{secrets.choice(string.ascii_uppercase)}{secrets.choice(string.ascii_lowercase)}{secrets.choice(string.digits)}#{body}"


def _principal(clinic_id: str) -> CurrentPrincipal:
    """The script acts as an administrator of the clinic; the audit trail reads admin:seed-doctors."""
    return CurrentPrincipal(user_id=uuid.uuid4(), subject="script:seed_doctors", roles=frozenset({"admin"}),
                            username="seed-doctors", clinic_id=clinic_id, auth_method="script")


def _preflight(clinic: onboarding.Clinic) -> list[str]:
    problems = []
    if not provisioning.configured():
        problems.append("OPENEMR_MYSQL_USER / OPENEMR_MYSQL_PASSWORD are not set in backend/.env.")
    elif provisioning.facility_name(clinic.facility_id) is None:
        problems.append(f"OpenEMR has no facility {clinic.facility_id} (hospital.hms_facility_id in the clinic YAML).")
    if not settings.KEYCLOAK_ADMIN_CLIENT_SECRET:
        problems.append("KEYCLOAK_ADMIN_CLIENT_SECRET is not set in backend/.env (README step 4).")
    return problems


def _exists(username: str) -> bool:
    return bool(provisioning.clashes(username)) or admin_client.username_or_email_taken(username, f"{username}@careflow.test")


CREDS_HEADER = """# CareFlow local test credentials - synthetic data only. Gitignored: never commit this file.
#   CareFlow app : http://localhost:3000      Keycloak : http://localhost:8500 (realm careflow)
#   OpenEMR      : http://localhost:8300      (admin / OPENEMR_ADMIN_PASSWORD from the root .env)
# Keycloak stores usernames lowercase.

# ---------------------------------------------------------------------------------------------
# CareFlow administrator (Keycloak role admin, attribute clinic_id) - add yours here
# ---------------------------------------------------------------------------------------------

# ---------------------------------------------------------------------------------------------
# Patients (self-registered from the home page; the password is shown once) - add them here
# ---------------------------------------------------------------------------------------------
"""


def _append_creds(created: list[tuple[str, str, str, str, str]], clinic: onboarding.Clinic) -> None:
    if not CREDS.exists():
        CREDS.write_text(CREDS_HEADER, encoding="utf-8")
    lines = [
        "",
        "# ---------------------------------------------------------------------------------------------",
        f"# Demo doctors - scripts/seed_doctors.py, {date.today().isoformat()} ({clinic.name}, clinic_id={clinic.id})",
        "# Same login in CareFlow (Doctor) and OpenEMR; the password is also the one the \"Confirm as\" box",
        f"# asks for when signing. Hours: {', '.join(DAYS)} {' and '.join(f'{s}-{e}' for s, e in RANGES)}, {WEEKS} weeks.",
        "# ---------------------------------------------------------------------------------------------",
        "# username            | password         | name                | department",
    ]
    lines += [f"{u:<21} | {p:<16} | {n:<19} | {d}" for u, p, n, d, _ in created]
    with CREDS.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--clinic", default=settings.DEFAULT_HOSPITAL_ID, help="clinic YAML stem (default: %(default)s)")
    parser.add_argument("--dry-run", action="store_true", help="show the plan, write nothing")
    args = parser.parse_args()

    principal = _principal(args.clinic)
    try:
        clinic = onboarding.clinic_for(principal)
    except DomainError as exc:
        print(f"Cannot seed doctors: {exc}")
        return 1
    try:
        problems = _preflight(clinic)
    except DomainError as exc:
        problems = [f"{exc} Is OpenEMR running (docker compose up -d openemr)?"]
    if problems:
        print("Cannot seed doctors:\n  - " + "\n  - ".join(problems))
        return 1

    departments = {d["id"]: d for d in clinic.departments}
    plan, skipped = [], []
    for username, first, last, dep_id in ROSTER:
        department = departments.get(dep_id)
        if department is None or not department.get("specialty_codes"):
            skipped.append(f"{username}: department {dep_id!r} is not in {clinic.id}")
        elif _exists(username):
            skipped.append(f"{username}: already exists")
        else:
            plan.append((username, first, last, department))

    for line in skipped:
        print(f"skip    {line}")
    if args.dry_run or not plan:
        for username, first, last, department in plan:
            print(f"would create {username} (Dr. {first} {last}, {department['name']})")
        if not plan:
            print("Nothing to create.")
        return 0

    created = []
    with SessionLocal() as db:
        for username, first, last, department in plan:
            password = _password()
            form = NewDoctorRequest(
                first_name=first, last_name=last, email=f"{username}@careflow.test", username=username,
                password=password, department_id=department["id"], specialty_code=department["specialty_codes"][0],
                days=DAYS, ranges=RANGES, start_date=clinic.today(), weeks=WEEKS,
            )
            try:
                onboarding.create(db, principal, form)
            except Exception as exc:  # noqa: BLE001 - report and carry on with the others
                print(f"FAILED  {username}: {exc}")
                continue
            created.append((username, password, f"Dr. {first} {last}", department["name"], department["id"]))
            print(f"created {username} (Dr. {first} {last}, {department['name']})")

    if created:
        _append_creds(created, clinic)
        print(f"\n{len(created)} doctor login(s) appended to {CREDS}")
    return 0 if len(created) == len(plan) else 1


if __name__ == "__main__":
    sys.exit(main())
