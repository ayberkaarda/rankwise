import type { SearchResult } from '../api/schemas';
import { percent } from '../lib/format';
import { contributionOf, type Scale, type Side } from './explain';

const SIDES: readonly Side[] = ['keyword', 'vector'];

/** How much of a result's score each side gave, drawn against the highest score there can be. */
export function ContributionBar({ result, scale }: { result: SearchResult; scale: Scale }) {
  const { explain } = result;

  if (scale.kind === 'single') {
    const score = result.score.toFixed(scale.digits);
    const what = scale.side === 'keyword' ? 'Keyword score' : 'Vector similarity';
    return (
      <div className="barline">
        <div className="bar" role="img" aria-label={`${what} ${score}`}>
          <span
            className={`seg-${scale.side}`}
            style={{ width: percent(scale.max > 0 ? result.score / scale.max : 0) }}
          />
        </div>
        <div className="total">
          <span className="vh">{what} </span>
          {score}
        </div>
      </div>
    );
  }

  const format = (value: number) => value.toFixed(scale.digits);
  const score = format(explain.fused_score ?? result.score);
  const given = SIDES.map((side) =>
    explain[side] ? `${side} ${format(contributionOf(explain, side))}` : `${side} none`,
  );
  const missing = SIDES.find((side) => explain[side] === null);

  return (
    <div className="barline">
      <div className="bar" role="img" aria-label={`Fused score ${score}: ${given.join(', ')}`}>
        {SIDES.filter((side) => explain[side] !== null).map((side) => (
          <span
            key={side}
            className={`seg-${side}`}
            style={{ width: percent(contributionOf(explain, side) / scale.max) }}
          >
            <b>{format(contributionOf(explain, side))}</b>
          </span>
        ))}
        {missing && scale.slot[missing] > 0 && (
          <span
            key="missing"
            className="seg-missing"
            style={{ width: percent(scale.slot[missing] / scale.max) }}
          >
            <span>
              no <span className="only-wide">{missing} </span>rank
            </span>
          </span>
        )}
      </div>
      <div className="total">
        <span className="vh">Fused score </span>
        {score}
      </div>
    </div>
  );
}
