import type { ReactNode } from 'react';

interface SegmentedProps<Value extends string> {
  name: string;
  legend: string;
  value: Value;
  options: readonly { value: Value; label: string; mark?: ReactNode }[];
  onChange: (value: Value) => void;
}

/** A radio group drawn as one control, so arrow keys move the choice as in any radio group. */
export function Segmented<Value extends string>({
  name,
  legend,
  value,
  options,
  onChange,
}: SegmentedProps<Value>) {
  return (
    <fieldset className="field">
      <legend className="label">{legend}</legend>
      <div className="segmented">
        {options.map((option) => (
          <label key={option.value} className={option.value === value ? 'on' : undefined}>
            <input
              type="radio"
              name={name}
              value={option.value}
              checked={option.value === value}
              onChange={() => {
                onChange(option.value);
              }}
            />
            {option.mark}
            {option.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
