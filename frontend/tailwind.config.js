/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        // Neutres « porcelaine » : teintés de vert, comme la sculpture
        slate: {
          50: '#f6f8f6', 100: '#ebeeec', 200: '#dbe0dd', 300: '#c0c9c4', 400: '#87928c',
          500: '#5f6a65', 600: '#48534e', 700: '#35403b', 800: '#222c28', 900: '#141c19',
        },
        ink: { 950: '#0c1210', 900: '#141c19', 800: '#1e2925', 700: '#2b3833' },
        brand: {
          50: '#eef1ff', 100: '#dfe5ff', 200: '#c0ccff', 500: '#4a67f5', 600: '#2f4de0', 700: '#243cb5', 900: '#16246b',
        },
        // Couleurs de l'état d'un défaut : les mêmes dans la 3D, les graphiques et les étiquettes
        found: '#e2401b',
        pending: '#eb9a0c',
        proven: '#0b8f63',
      },
      fontFamily: {
        sans: ['Archivo Variable', 'Archivo', 'Segoe UI', 'system-ui', 'sans-serif'],
        mono: ['JetBrains Mono Variable', 'JetBrains Mono', 'ui-monospace', 'Consolas', 'monospace'],
      },
      boxShadow: {
        card: '0 1px 0 rgba(255,255,255,0.8) inset, 0 1px 2px rgba(20,28,25,0.05), 0 8px 24px -16px rgba(20,28,25,0.18)',
      },
    },
  },
  plugins: [],
}
