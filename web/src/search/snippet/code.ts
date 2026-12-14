import type { Token, TokenKind } from './segments';

interface Language {
  lineComment: string;
  blockComments: boolean;
  /** Delimiters of strings that may contain line breaks, longest first. */
  longQuotes: readonly string[];
  /** Backticks with `${expression}` inside. */
  templates: boolean;
  /** Slashes can enclose a regular expression. */
  regexps: boolean;
  keywords: ReadonlySet<string>;
  /** Words that are only keywords in front of a name, a brace or a string, such as `type` or `from`. */
  contextual: ReadonlySet<string>;
}

const words = (text: string): ReadonlySet<string> => new Set(text.split(' '));

const LANGUAGES: Record<string, Language> = {
  python: {
    lineComment: '#',
    blockComments: false,
    longQuotes: ['"""', "'''"],
    templates: false,
    regexps: false,
    keywords: words(
      'and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield',
    ),
    contextual: words('match case'),
  },
  typescript: {
    lineComment: '//',
    blockComments: true,
    longQuotes: [],
    templates: true,
    regexps: true,
    keywords: words(
      'async await break case catch class const continue debugger default delete do else enum export extends finally for function if implements import in instanceof interface let new private protected public return static switch throw try typeof var while with yield',
    ),
    contextual: words(
      'abstract as asserts declare from get infer is keyof namespace of override readonly satisfies set type unique',
    ),
  },
  go: {
    lineComment: '//',
    blockComments: true,
    longQuotes: ['`'],
    templates: false,
    regexps: false,
    keywords: words(
      'break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var',
    ),
    contextual: words(''),
  },
  java: {
    lineComment: '//',
    blockComments: true,
    longQuotes: ['"""'],
    templates: false,
    regexps: false,
    keywords: words(
      'abstract assert break case catch class const continue default do else enum extends final finally for goto if implements import instanceof interface native new package private protected public return static strictfp switch synchronized throw throws transient try volatile while',
    ),
    contextual: words('module non-sealed permits record sealed var yield'),
  },
};

const WORD = /[\p{L}_$][\p{L}\p{N}_$]*/uy;
const NUMBER = /[\p{N}][\p{L}\p{N}_.]*/uy;
const AFTER_CONTEXTUAL = /[ \t]+(?=[\p{L}_${*'"[@])/uy;
/** After one of these, a slash starts a regular expression. After a value, it divides. */
const BEFORE_REGEXP = /[([{,;:=!&|?+\-*%~^<>\n]/;
const REGEXP_AFTER_WORD = words(
  'return typeof case in of delete void throw new else do await yield',
);

/**
 * Split code into keywords, comments and strings, which is all that a snippet shows. The scan only moves
 * forward and never tries a second reading of the same characters, so a hostile file cannot slow it down.
 * It also copes with a piece of a file, such as a method without its class.
 */
export function tokenizeCode(text: string, lang: string): Token[] {
  const language = Object.hasOwn(LANGUAGES, lang) ? LANGUAGES[lang] : undefined;
  if (!language) return [];
  const { keywords, contextual, lineComment, longQuotes } = language;

  const tokens: Token[] = [];
  // For each quote, the end of a line that is known to have no closing one.
  const unclosed = new Map<string, number>();
  // Open braces inside each `${` that the scan is in, the innermost last.
  const braces: number[] = [];
  let previous = '\n';
  let at = 0;

  const take = (end: number, kind: TokenKind) => {
    const last = tokens.at(-1);
    if (last?.kind === kind && last.end === at) last.end = end;
    else tokens.push({ start: at, end, kind });
    at = end;
  };
  const endOf = (found: number, length: number) => (found === -1 ? text.length : found + length);
  const match = (pattern: RegExp, from: number) => {
    pattern.lastIndex = from;
    return pattern.exec(text)?.[0] ?? '';
  };

  /** The end of a quoted part on this line, or -1 when it does not close. */
  const closing = (quote: string): number => {
    if (at < (unclosed.get(quote) ?? 0)) return -1;
    let inClass = false;
    let end = at + 1;
    for (; end < text.length; end += 1) {
      const character = text.charAt(end);
      if (character === '\n') break;
      if (character === '\\') end += 1;
      else if (quote === '/' && character === '[') inClass = true;
      else if (quote === '/' && character === ']') inClass = false;
      else if (character === quote && !inClass) return end + 1;
    }
    unclosed.set(quote, end);
    return -1;
  };

  /** From inside a template: up to its end, or up to the next `${`. */
  const template = (from: number) => {
    let end = from;
    while (end < text.length) {
      const character = text.charAt(end);
      if (character === '\\') {
        end += 2;
      } else if (character === '`') {
        take(end + 1, 'string');
        return;
      } else if (character === '$' && text.charAt(end + 1) === '{') {
        take(end, 'string');
        at = end + 2;
        braces.push(0);
        previous = '{';
        return;
      } else {
        end += 1;
      }
    }
    take(text.length, 'string');
  };

  while (at < text.length) {
    const character = text.charAt(at);
    const long = longQuotes.find((quote) => text.startsWith(quote, at));

    if (text.startsWith(lineComment, at)) {
      take(endOf(text.indexOf('\n', at), 0), 'comment');
    } else if (language.blockComments && text.startsWith('/*', at)) {
      take(endOf(text.indexOf('*/', at + 2), 2), 'comment');
    } else if (long) {
      take(endOf(text.indexOf(long, at + long.length), long.length), 'string');
      previous = '"';
    } else if (language.templates && character === '`') {
      template(at + 1);
      if (previous !== '{') previous = '"';
    } else if (character === '"' || character === "'") {
      const end = closing(character);
      if (end === -1) at += 1;
      else take(end, 'string');
      previous = '"';
    } else if (language.regexps && character === '/' && BEFORE_REGEXP.test(previous)) {
      const end = closing('/');
      if (end === -1) at += 1;
      else take(end, 'string');
      previous = '"';
    } else if (braces.length > 0 && (character === '{' || character === '}')) {
      const depth = braces.pop() ?? 0;
      at += 1;
      previous = character;
      if (character === '{') braces.push(depth + 1);
      else if (depth > 0) braces.push(depth - 1);
      else template(at);
    } else {
      const word = match(WORD, at) || match(NUMBER, at);
      if (!word) {
        // A line break ends an expression in front of a regular expression, other spaces do not count.
        if (character.trim() || character === '\n') previous = character;
        at += 1;
        continue;
      }
      const isName = previous === '.';
      const isKeyword =
        !isName &&
        (keywords.has(word) ||
          (contextual.has(word) && match(AFTER_CONTEXTUAL, at + word.length) !== ''));
      previous = language.regexps && REGEXP_AFTER_WORD.has(word) && !isName ? ';' : 'a';
      if (isKeyword) take(at + word.length, 'keyword');
      else at += word.length;
    }
  }
  return tokens;
}
