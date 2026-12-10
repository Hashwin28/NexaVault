import React from 'react';
import { Check } from 'lucide-react';

export const Checkbox = ({
  id,
  checked,
  onChange,
  label,
  disabled = false,
  className = '',
}) => {
  return (
    <label
      htmlFor={id}
      className={`inline-flex items-center gap-2.5 cursor-pointer select-none text-xs font-medium text-ink-secondary hover:text-ink transition-colors duration-150 ${disabled ? 'opacity-50 cursor-not-allowed' : ''} ${className}`}
    >
      <div className="relative flex items-center justify-center">
        <input
          id={id}
          type="checkbox"
          checked={checked}
          onChange={onChange}
          disabled={disabled}
          className="sr-only peer"
        />
        <div className="w-4 h-4 rounded border border-hairline bg-surface peer-checked:bg-accent peer-checked:border-accent peer-focus-visible:ring-2 peer-focus-visible:ring-accent/40 transition-all duration-150 flex items-center justify-center">
          {checked && <Check size={12} className="text-white dark:text-stone-950 stroke-[2.5]" />}
        </div>
      </div>
      {label && <span>{label}</span>}
    </label>
  );
};
