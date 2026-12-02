"use client";

import { useRef, useState, type KeyboardEvent } from "react";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/form";
import { Icons } from "@/components/ui/icons";
import { ATTACHMENT_ACCEPT, ATTACHMENT_KINDS, MAX_BATCH_FILES, MAX_UPLOAD_MB, uploadProblem } from "@/lib/constants";
import { cn } from "@/lib/utils";

interface PendingFile {
  id: number;
  file: File;
  kind: string;
}

function formatSize(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function Composer({
  onSend, disabled, busy, requireConsent, consented, onConsentChange, placeholder, initialText,
  onAttach, uploading,
}: {
  onSend: (text: string) => void;
  disabled?: boolean;
  busy?: boolean;
  requireConsent: boolean;
  consented: boolean;
  onConsentChange: (v: boolean) => void;
  placeholder?: string;
  /** Starting draft text. Read once at mount - the caller remounts this component (via a
   * `key`) to apply a new one. */
  initialText?: string;
  /** Attach documents without leaving the conversation, each labelled with its kind. Omit to
   * hide the attach control. */
  onAttach?: (items: { file: File; kind: string }[]) => void;
  uploading?: boolean;
}) {
  const [text, setText] = useState(initialText ?? "");
  const [attachOpen, setAttachOpen] = useState(false);
  // Files first, kinds second, each deliberately unselected - nothing is uploaded under
  // whatever kind happens to be first in the list.
  const [pending, setPending] = useState<PendingFile[]>([]);
  const nextFileId = useRef(0);
  const fileRef = useRef<HTMLInputElement>(null);
  const overLimit = pending.length > MAX_BATCH_FILES;
  const ready = pending.length > 0 && !overLimit && pending.every((p) => p.kind && !uploadProblem(p.file));

  function addFiles(files: File[]) {
    const added = files.map((file) => ({ id: nextFileId.current++, file, kind: "" }));
    setPending((list) => [...list, ...added]);
  }

  function closeAttach() {
    setPending([]);
    setAttachOpen(false);
  }
  const ref = useRef<HTMLTextAreaElement>(null);
  const canSend = text.trim().length > 0 && !disabled && !busy && (!requireConsent || consented);

  function focusAndSize(el: HTMLTextAreaElement | null) {
    ref.current = el;
    if (!el || !initialText) return;
    el.focus();
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }

  function submit() {
    if (!canSend) return;
    onSend(text);
    setText("");
    if (ref.current) ref.current.style.height = "auto";
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  }

  return (
    <div className="space-y-3">
      {requireConsent ? (
        <label className="flex cursor-pointer items-start gap-3 rounded-md border border-line bg-sunken px-3.5 py-3 text-sm leading-5 text-fg-muted">
          <input type="checkbox" checked={consented} onChange={(e) => onConsentChange(e.target.checked)} className="mt-0.5 h-4 w-4 shrink-0 accent-brand" />
          <span>I understand this is a demo and agree to the processing of the information I share. A clinician reviews everything before any decision is made.</span>
        </label>
      ) : null}

      {onAttach && attachOpen ? (
        <div className="rounded-lg border border-line bg-sunken px-3.5 py-3">
          <input
            ref={fileRef} type="file" multiple className="sr-only" accept={ATTACHMENT_ACCEPT}
            onChange={(e) => {
              const picked = Array.from(e.target.files ?? []);
              if (picked.length) addFiles(picked);
              e.target.value = "";
            }}
          />
          {!pending.length ? (
            <div className="flex items-center justify-between gap-2">
              <p className="text-xs text-fg-muted">
                Attach reports, lab results or other documents. Up to {MAX_BATCH_FILES} files, {MAX_UPLOAD_MB} MB each.
              </p>
              <div className="flex shrink-0 gap-2">
                <Button type="button" size="sm" disabled={disabled} icon={<Icons.upload size={14} />}
                  onClick={() => fileRef.current?.click()}>
                  Choose files
                </Button>
                <Button type="button" size="sm" variant="ghost" onClick={closeAttach}>Cancel</Button>
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              <p className="text-xs font-medium text-fg-muted">What kind of document is each file?</p>
              <ul className="space-y-2">
                {pending.map((p) => {
                  const problem = uploadProblem(p.file);
                  return (
                    <li key={p.id} className="rounded-md border border-line bg-surface px-3 py-2">
                      <div className="flex flex-wrap items-center gap-2 text-sm">
                        <Icons.file size={16} className="shrink-0 text-fg-muted" />
                        <span className="min-w-0 flex-1 truncate font-medium" title={p.file.name}>{p.file.name}</span>
                        <span className="shrink-0 text-xs text-fg-subtle">{formatSize(p.file.size)}</span>
                        <Button type="button" size="sm" variant="ghost" aria-label={`Remove ${p.file.name}`}
                          className="h-8 w-8 shrink-0 px-0" icon={<Icons.x size={14} />}
                          onClick={() => setPending((list) => list.filter((x) => x.id !== p.id))} />
                      </div>
                      {problem ? (
                        <p className="mt-1.5 text-xs text-danger">{problem}. Remove it or choose a smaller copy.</p>
                      ) : (
                        <div className="mt-2">
                          <label htmlFor={`attach-kind-${p.id}`} className="sr-only">Document type for {p.file.name}</label>
                          <Select id={`attach-kind-${p.id}`} value={p.kind} disabled={disabled}
                            onChange={(e) => {
                              const kind = e.target.value;
                              setPending((list) => list.map((x) => (x.id === p.id ? { ...x, kind } : x)));
                            }}>
                            <option value="" disabled>Select a document type…</option>
                            {ATTACHMENT_KINDS.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
                          </Select>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
              {overLimit ? (
                <p className="text-xs text-danger">Attach at most {MAX_BATCH_FILES} files at a time.</p>
              ) : null}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Button type="button" size="sm" variant="ghost" disabled={disabled || pending.length >= MAX_BATCH_FILES}
                  icon={<Icons.plus size={14} />} onClick={() => fileRef.current?.click()}>
                  Add more
                </Button>
                <div className="flex gap-2">
                  <Button type="button" size="sm" variant="ghost" onClick={closeAttach}>Cancel</Button>
                  <Button type="button" size="sm" loading={uploading} disabled={disabled || !ready}
                    onClick={() => { onAttach(pending.map(({ file, kind }) => ({ file, kind }))); closeAttach(); }}>
                    {pending.length === 1 ? "Attach" : `Attach ${pending.length} files`}
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>
      ) : null}

      <div className={cn(
        "flex items-end gap-2 rounded-lg border border-line bg-surface p-2 shadow-card transition-colors focus-within:border-brand-ring focus-within:ring-2 focus-within:ring-brand-ring/25",
        disabled && "opacity-60",
      )}>
        {onAttach ? (
          <Button
            type="button" variant="ghost" onClick={() => setAttachOpen((v) => !v)} disabled={disabled}
            aria-label="Attach a document" aria-expanded={attachOpen} title="Attach a document"
            className="h-11 w-11 shrink-0 px-0" icon={<Icons.paperclip size={18} />}
          />
        ) : null}
        <label htmlFor="intake-composer" className="sr-only">Your message</label>
        <textarea
          id="intake-composer"
          ref={focusAndSize}
          rows={1}
          value={text}
          disabled={disabled}
          placeholder={placeholder ?? "Describe what brings you in today…"}
          onChange={(e) => {
            setText(e.target.value);
            e.target.style.height = "auto";
            e.target.style.height = `${Math.min(e.target.scrollHeight, 180)}px`;
          }}
          onKeyDown={onKey}
          className="max-h-44 min-h-11 flex-1 resize-none bg-transparent px-2 py-2.5 text-[15px] leading-6 text-fg placeholder:text-fg-subtle focus:outline-none"
        />
        <Button type="button" onClick={submit} disabled={!canSend} loading={busy} aria-label="Send message" className="h-11 w-11 shrink-0 px-0" icon={<Icons.send size={18} />} />
      </div>
      <p className="px-1 text-xs text-fg-subtle">
        Enter to send · Shift+Enter for a new line{onAttach ? " · paperclip to attach reports" : ""}. If this is an emergency, call your local emergency number.
      </p>
    </div>
  );
}