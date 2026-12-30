;(function () {
  var choice = null
  try {
    choice = localStorage.getItem('nestyx-gate.theme')
  } catch {
    // Storage can be blocked; the system setting is a fine answer.
  }
  var dark = choice === 'dark' || (choice !== 'light' && matchMedia('(prefers-color-scheme: dark)').matches)
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
})()
