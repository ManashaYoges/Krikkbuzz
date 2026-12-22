/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        canvas: '#090f1d',
        surface: '#101828',
        elevated: '#172236',
        borderline: '#23324d',
        accent: {
          DEFAULT: '#4ade80',
          hover: '#22c55e',
          muted: '#14532d',
        },
        cricket: {
          four: '#38bdf8',
          six: '#4ade80',
          wicket: '#f87171',
          extra: '#fbbf24',
          dot: '#64748b',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },
    },
  },
  plugins: [],
};
