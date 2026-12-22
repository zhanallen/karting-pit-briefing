import plugin from 'tailwindcss/plugin';

/** @type {import('tailwindcss').Config} */
export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        racing: {
          dark: '#0a0d14',
          card: '#121722',
          border: '#1e2638',
          cyan: '#00f2fe',
          purple: '#b02a37',
          best: '#a855f7',
          green: '#10b981',
          red: '#ef4444',
          yellow: '#f59e0b'
        }
      },
      spacing: {
        '4.5': '1.125rem',
      },
      /*
       * Z-index layer scale — single source of truth.
       * Values are backed by CSS custom properties declared in src/index.css (:root).
       * Never use arbitrary z-[...] values; pick a semantic layer instead.
       */
      zIndex: {
        base: 'var(--z-base, 0)',             // 0
        raised: 'var(--z-raised, 10)',         // 10  map floating controls, sticky table header / first column
        sticky: 'var(--z-sticky, 30)',         // 30  sticky table corner cells
        header: 'var(--z-header, 40)',         // 40  app sticky header
        dropdown: 'var(--z-dropdown, 50)',     // 50
        fullscreen: 'var(--z-fullscreen, 60)', // 60  fullscreen map (above header)
        backdrop: 'var(--z-backdrop, 70)',     // 70  modal backdrop
        modal: 'var(--z-modal, 80)',           // 80  SessionManagerModal
        tooltip: 'var(--z-tooltip, 90)',       // 90
        toast: 'var(--z-toast, 100)',          // 100
      }
    },
  },
  plugins: [
    plugin(({ addVariant }) => {
      // Touch-first devices (iPad / phones): enlarge hit targets without affecting desktop density.
      addVariant('touch', '@media (pointer: coarse)');
      addVariant('pointer-coarse', '@media (pointer: coarse)');
      // Devices with no hover capability: fallback for hover-only affordances.
      addVariant('hover-none', '@media (hover: none)');
    }),
  ],
}
