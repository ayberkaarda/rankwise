// Runs before the first paint, so the page never flashes in the wrong theme.
// A file of its own because the content security policy allows no inline scripts.
(function () {
  var theme = null;
  try {
    theme = localStorage.getItem('rankwise-theme');
  } catch {
    // Storage is blocked: follow the operating system.
  }
  if (theme !== 'dark' && theme !== 'light') {
    theme = matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  }
  document.documentElement.dataset.theme = theme;
})();
