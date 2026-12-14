import { type DragEvent, type SyntheticEvent, useRef, useState } from 'react';

import { addRepository, submitProblem, uploadDocument } from '../api/client';
import { Problem } from '../components/Problem';
import { useDraft, useInterrupted } from '../session/drafts';

const UNANSWERED =
  'Your session ended while this was being sent. If it is not in the list, add it again.';
const EXTENSIONS = ['.md', '.pdf', '.txt'];

function checkUrl(value: string): string | null {
  const complete = 'Enter a full URL, starting with https://';
  if (!URL.canParse(value)) return complete;
  const { protocol, hostname } = new URL(value);
  return (protocol === 'https:' || protocol === 'http:') && hostname ? null : complete;
}

/** `onAdded` gets the name of what was accepted, after the server has taken it. */
export function AddSource({ onAdded }: { onAdded: (name: string) => void }) {
  return (
    <section className="panel" id="add" tabIndex={-1} aria-labelledby="add-title">
      <h2 id="add-title">Add a source</h2>
      <div className="add">
        <RepositoryForm onAdded={onAdded} />
        <DocumentDrop onAdded={onAdded} />
      </div>
    </section>
  );
}

function RepositoryForm({ onAdded }: { onAdded: (name: string) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [uri, setUri] = useDraft('repository', '');
  const [busy, setBusy] = useState(false);
  const interrupted = useInterrupted('sending repository', busy);
  const [problem, setProblem] = useState(interrupted ? UNANSWERED : null);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    if (busy) return;
    const value = uri.trim();
    const invalid = checkUrl(value);
    setProblem(invalid);
    if (invalid) {
      input.current?.focus();
      return;
    }
    setBusy(true);
    try {
      await addRepository(value);
      setUri('');
      onAdded(value);
    } catch (error) {
      setProblem(submitProblem(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form noValidate onSubmit={(event) => void submit(event)}>
      <div className="field">
        <label className="label" htmlFor="uri">
          Repository URL
        </label>
        <input
          ref={input}
          className="input"
          id="uri"
          type="url"
          autoComplete="off"
          spellCheck={false}
          placeholder="https://"
          value={uri}
          aria-invalid={problem !== null}
          aria-describedby={problem ? 'uri-problem' : undefined}
          onChange={(event) => {
            setUri(event.target.value);
            setProblem(null);
          }}
          onBlur={() => {
            if (uri.trim()) setProblem(checkUrl(uri.trim()));
          }}
        />
        <Problem id="uri-problem" message={problem} />
      </div>
      {/* Not disabled while it works, because a disabled button drops the focus. */}
      <button className="btn pri" type="submit" aria-disabled={busy}>
        {busy ? 'Adding' : 'Index repository'}
      </button>
    </form>
  );
}

function DocumentDrop({ onAdded }: { onAdded: (name: string) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState<string | null>(null);
  const interrupted = useInterrupted('sending document', uploading !== null);
  const [problem, setProblem] = useState(interrupted ? UNANSWERED : null);
  const [over, setOver] = useState(false);

  async function upload(files: readonly File[]) {
    if (uploading !== null) return;
    setProblem(null);
    for (const file of files) {
      const name = file.name.toLowerCase();
      if (!EXTENSIONS.some((extension) => name.endsWith(extension))) {
        setProblem(`${file.name} is not a Markdown, PDF or text file.`);
        break;
      }
      setUploading(file.name);
      try {
        await uploadDocument(file);
        onAdded(file.name);
      } catch (error) {
        setProblem(`${file.name}: ${submitProblem(error)}`);
        break;
      }
    }
    setUploading(null);
  }

  return (
    <div className="document">
      <div
        className={over ? 'drop over' : 'drop'}
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={(event: DragEvent<HTMLDivElement>) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false);
        }}
        onDrop={(event) => {
          event.preventDefault();
          setOver(false);
          void upload([...event.dataTransfer.files]);
        }}
      >
        <h3 className="small">Or a document</h3>
        <p className="small dim" role="status">
          {uploading === null
            ? 'Drop a Markdown, PDF or text file here.'
            : `Uploading ${uploading}`}
        </p>
        <button className="btn" type="button" onClick={() => input.current?.click()}>
          Choose a file
        </button>
        <input
          ref={input}
          type="file"
          hidden
          multiple
          accept={EXTENSIONS.join(',')}
          aria-label="Document"
          onChange={(event) => {
            const files = [...(event.target.files ?? [])];
            // Without this, choosing the same file again would not count as a change.
            event.target.value = '';
            void upload(files);
          }}
        />
        <Problem id="file-problem" message={problem} />
      </div>
    </div>
  );
}
