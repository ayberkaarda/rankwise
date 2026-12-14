import type { SearchResult } from '../api/schemas';
import { resultId, titleOf } from './describe';
import type { Side } from './explain';

/** Results and ranks that share one scale. Deeper ranks go below the line. */
const NEAR = 10;

const AXIS: Record<Side, number> = { keyword: 50, vector: 294 };
const BOX = { left: 152, right: 192, centre: 172 };
const BEND = 52;
const WIDTH = 344;

const nearY = (rank: number) => 44 + (rank - 1) * 30;
const deepY = (index: number) => 366 + index * 22;

interface RankMapProps {
  results: readonly SearchResult[];
  candidates: number;
  /** The result whose lines stand out, or null to draw all alike. */
  active: string | null;
  onActivate: (key: string | null) => void;
}

/** Keyword rank on the left, final rank in the middle, vector rank on the right. */
export function RankMap({ results, candidates, active, onActivate }: RankMapProps) {
  const shown = results.slice(0, NEAR);
  const ranks = (side: Side) =>
    shown.flatMap(({ explain }) => explain[side]?.rank ?? []).sort((a, b) => a - b);
  const used = { keyword: ranks('keyword'), vector: ranks('vector') };
  const deep = {
    keyword: used.keyword.filter((rank) => rank > NEAR),
    vector: used.vector.filter((rank) => rank > NEAR),
  };
  const deepRows = Math.max(deep.keyword.length, deep.vector.length);
  const height = deepRows > 0 ? 356 + deepRows * 22 : 332;

  const axisY = (side: Side, rank: number) =>
    rank <= NEAR ? nearY(rank) : deepY(deep[side].indexOf(rank));
  const isActive = shown.some((result) => resultId(result) === active);
  const fade = (result: SearchResult) =>
    isActive && resultId(result) !== active ? 'faded' : undefined;

  return (
    <svg
      className="map"
      viewBox={`0 0 ${WIDTH} ${height}`}
      role="group"
      aria-label="Rank map: keyword rank, fused rank and vector rank for each result"
    >
      <text className="head" x="4" y="16">
        Keyword
      </text>
      <text className="head" x={BOX.centre} y="16" textAnchor="middle">
        Fused
      </text>
      <text className="head" x="340" y="16" textAnchor="end">
        Vector
      </text>
      {deepRows > 0 && (
        <>
          <path className="rule" d="M4 340h340" />
          <text x={BOX.centre} y={height - 8} textAnchor="middle">
            ranks {NEAR + 1} to {candidates}
          </text>
        </>
      )}
      {(['keyword', 'vector'] as const).map((side) =>
        Array.from({ length: NEAR }, (_, index) => index + 1)
          .filter((rank) => !used[side].includes(rank))
          .map((rank) => (
            <circle
              key={`${side}-${rank}`}
              className="unused"
              cx={AXIS[side]}
              cy={nearY(rank)}
              r="2.5"
            />
          )),
      )}
      {shown.map((result) => {
        const { keyword, vector } = result.explain;
        const boxY = nearY(result.rank);
        return (
          // The key is the chunk, so after a new ranking each line moves with its result.
          <g key={resultId(result)} className={fade(result)}>
            {keyword && (
              <path
                className="line-keyword"
                d={link(AXIS.keyword, axisY('keyword', keyword.rank), BOX.left, boxY)}
              />
            )}
            {vector && (
              <path
                className="line-vector"
                d={link(AXIS.vector, axisY('vector', vector.rank), BOX.right, boxY)}
              />
            )}
          </g>
        );
      })}
      {shown.map((result) => {
        const { keyword, vector } = result.explain;
        const keywordY = keyword ? axisY('keyword', keyword.rank) : 0;
        const vectorY = vector ? axisY('vector', vector.rank) : 0;
        return (
          <g key={resultId(result)} className={fade(result)}>
            {keyword && (
              <>
                <rect
                  className="dot-keyword"
                  x={AXIS.keyword - 5}
                  y={keywordY - 5}
                  width="10"
                  height="10"
                  rx="2"
                />
                <text x={AXIS.keyword - 14} y={keywordY + 4.5} textAnchor="end">
                  {keyword.rank}
                </text>
              </>
            )}
            {vector && (
              <>
                <circle className="dot-vector" cx={AXIS.vector} cy={vectorY} r="5" />
                <text x={AXIS.vector + 14} y={vectorY + 4.5}>
                  {vector.rank}
                </text>
              </>
            )}
          </g>
        );
      })}
      {shown.map((result) => {
        const { keyword, vector } = result.explain;
        const activate = () => {
          onActivate(resultId(result));
        };
        const reset = () => {
          onActivate(null);
        };
        return (
          <a
            key={result.rank}
            href={`#r${result.rank}`}
            aria-label={`Result ${result.rank}, ${titleOf(result)}: keyword ${
              keyword ? `rank ${keyword.rank}` : 'none'
            }, vector ${vector ? `rank ${vector.rank}` : 'none'}`}
            onPointerEnter={activate}
            onPointerLeave={reset}
            onFocus={activate}
            onBlur={reset}
          >
            <rect
              className="box"
              x={BOX.left}
              y={nearY(result.rank) - 12}
              width={BOX.right - BOX.left}
              height="24"
              rx="4"
            />
            <text className="place" x={BOX.centre} y={nearY(result.rank) + 5} textAnchor="middle">
              {result.rank}
            </text>
          </a>
        );
      })}
    </svg>
  );
}

/** A curve that leaves the axis and enters the box level. */
function link(axisX: number, axisY: number, boxX: number, boxY: number): string {
  const bend = boxX > axisX ? BEND : -BEND;
  return `M${axisX} ${axisY}C${axisX + bend} ${axisY} ${boxX - bend} ${boxY} ${boxX} ${boxY}`;
}
