import { type Range, segment, type Token } from './segments';

interface RunsProps {
  text: string;
  range: Range;
  tokens: readonly Token[];
  matches: readonly Range[];
}

/** Text with its syntax and matches. Chunk text is untrusted, so it only ever becomes text nodes. */
export function Runs({ text, range, tokens, matches }: RunsProps) {
  return segment(text, range, tokens, matches).map((run) => {
    const parts = run.parts.map((part) =>
      part.kind ? (
        <span key={part.start} className={`tok-${part.kind}`}>
          {part.text}
        </span>
      ) : (
        part.text
      ),
    );
    return run.match ? <mark key={run.start}>{parts}</mark> : <span key={run.start}>{parts}</span>;
  });
}
