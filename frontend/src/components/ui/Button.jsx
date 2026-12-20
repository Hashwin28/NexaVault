import React from 'react';
import { Loader2 } from 'lucide-react';

export const Button = ({
  children,
  type = 'button',
  variant = 'primary',
  size = 'md',
  isLoading = false,
  disabled = false,
  onClick,
  icon: Icon,
  endIcon: EndIcon,
  className = '',
  ...props
}) => {
  const baseClasses = 'inline-flex items-center justify-center font-sans font-medium transition-all duration-150 rounded-lg select-none outline-none focus-visible:ring-2 focus-visible:ring-accent/40 disabled:opacity-50 disabled:cursor-not-allowed active:scale-[0.995]';

  const variants = {
    primary: 'bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950 font-semibold border border-transparent',
    secondary: 'bg-subtle hover:bg-surface text-ink border border-hairline',
    outline: 'bg-transparent hover:bg-subtle text-ink-secondary hover:text-ink border border-hairline',
    ghost: 'bg-transparent hover:bg-subtle text-ink-secondary hover:text-ink',
  };

  const sizes = {
    sm: 'text-xs px-3 py-1.5 gap-1.5',
    md: 'text-sm px-4 py-2.5 gap-2',
    lg: 'text-base px-5 py-3 gap-2.5',
  };

  return (
    <button
      type={type}
      disabled={disabled || isLoading}
      onClick={onClick}
      className={`${baseClasses} ${variants[variant]} ${sizes[size]} ${className}`}
      {...props}
    >
      {isLoading ? (
        <>
          <Loader2 className="animate-spin text-current" size={size === 'sm' ? 14 : 18} />
          <span>Signing in...</span>
        </>
      ) : (
        <>
          {Icon && <Icon size={size === 'sm' ? 14 : 18} />}
          <span>{children}</span>
          {EndIcon && <EndIcon size={size === 'sm' ? 14 : 18} />}
        </>
      )}
    </button>
  );
};
