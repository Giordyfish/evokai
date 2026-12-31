// The language and the theme chosen in Evokai's pages: the program puts them in the address (`#it.light`). It runs before
// anything is drawn. `system` follows the computer, also when it changes.
{
  const [spoken, theme] = location.hash.slice(1).split('.')
  const dark = matchMedia('(prefers-color-scheme: dark)')
  const dress = () => {
    document.documentElement.dataset.theme = theme === 'light' || theme === 'dark' ? theme : dark.matches ? 'dark' : 'light'
  }
  dress()
  dark.addEventListener('change', dress)
  window.LANGUAGE = spoken === 'it' ? 'it' : 'en'
}
