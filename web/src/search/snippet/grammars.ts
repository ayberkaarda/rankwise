import go from 'highlight.js/lib/languages/go';
import java from 'highlight.js/lib/languages/java';
import markdown from 'highlight.js/lib/languages/markdown';
import python from 'highlight.js/lib/languages/python';
import typescript from 'highlight.js/lib/languages/typescript';
import { createLowlight } from 'lowlight';

import type { Token, TokenKind } from './segments';

/**
 * The only module that loads grammars, so it is imported lazily. The tokeniser works on a tree, not on
 * HTML, and it copes with fragments such as an indented method without its class.
 */
const lowlight = createLowlight({ go, java, markdown, python, typescript });

type Tree = ReturnType<typeof lowlight.highlight>;
type Node = Tree['children'][number];

/**
 * Colour in code always means a matched term, so the design separates syntax by weight and ink only and
 * just these classes matter. `null` resets to plain, for an expression inside a template string.
 */
const KINDS: Record<string, TokenKind | null> = {
  'hljs-keyword': 'keyword',
  'hljs-comment': 'comment',
  'hljs-string': 'string',
  'hljs-regexp': 'string',
  'hljs-subst': null,
  'hljs-section': 'heading',
  'hljs-code': 'code',
  'hljs-strong': 'strong',
  'hljs-emphasis': 'emphasis',
  'hljs-link': 'syntax',
  'hljs-bullet': 'syntax',
};

export function tokenize(text: string, lang: string): Token[] {
  if (!lowlight.registered(lang)) return [];
  const tokens: Token[] = [];
  let position = 0;

  const visit = (node: Node, kind: TokenKind | null) => {
    if (node.type === 'text') {
      const start = position;
      position += node.value.length;
      const last = tokens.at(-1);
      if (kind === null) return;
      if (last?.kind === kind && last.end === start) last.end = position;
      else tokens.push({ start, end: position, kind });
    } else if (node.type === 'element') {
      const classes = node.properties.className;
      const known = Array.isArray(classes)
        ? classes.map(String).find((name) => name in KINDS)
        : undefined;
      for (const child of node.children) visit(child, known ? (KINDS[known] ?? null) : kind);
    }
  };

  for (const node of lowlight.highlight(lang, text).children) visit(node, null);
  return lang === 'markdown' ? tokens.flatMap((token) => splitMarkers(text, token)) : tokens;
}

const MARKED_UP = new Set<TokenKind>(['code', 'strong', 'emphasis']);

/** Tell the backticks and stars around a phrase from the phrase, so that they can step back. */
function splitMarkers(text: string, token: Token): Token[] {
  // The text of a link is called a string, but it reads as part of the sentence.
  if (token.kind === 'string') return [];
  if (!MARKED_UP.has(token.kind)) return [token];
  const content = text.slice(token.start, token.end);
  const start = token.start + (/^[`*_]+/.exec(content)?.[0].length ?? 0);
  const end = token.end - (/[`*_]+$/.exec(content)?.[0].length ?? 0);
  if (start >= end) return [token];
  return [
    { start: token.start, end: start, kind: 'syntax' as const },
    { start, end, kind: token.kind },
    { start: end, end: token.end, kind: 'syntax' as const },
  ].filter((part) => part.start < part.end);
}
