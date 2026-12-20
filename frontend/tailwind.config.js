/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        canvas: 'var(--bg-primary)',
        sidebar: 'var(--bg-sidebar)',
        surface: 'var(--bg-surface)',
        subtle: 'var(--bg-subtle)',
        hairline: 'var(--border-hairline)',
        ink: {
          DEFAULT: 'var(--text-primary)',
          secondary: 'var(--text-secondary)',
          muted: 'var(--text-muted)',
        },
        accent: {
          DEFAULT: 'var(--accent)',
          hover: 'var(--accent-hover)',
          subtle: 'var(--accent-subtle)',
          border: 'var(--accent-border)',
        },
        vault: {
          bg: 'var(--bg-primary)',
          canvas: 'var(--bg-subtle)',
          surface: 'var(--bg-surface)',
          elevated: 'var(--bg-subtle)',
          border: 'var(--border-hairline)',
          'border-teal': 'var(--accent-border)',
          muted: 'var(--text-secondary)',
          heading: 'var(--text-primary)',
        },
      },
      fontFamily: {
        sans: ['Inter', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'Monaco', 'Consolas', 'monospace'],
        display: ['Inter', '-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto', 'sans-serif'],
      },
      boxShadow: {
        'teal-glow': 'none',
        'teal-focus': '0 0 0 2px var(--accent-ring)',
        'card-subtle': '0 1px 2px 0 rgba(24, 24, 27, 0.04)',
      },
    },
  },
  plugins: [],
};
