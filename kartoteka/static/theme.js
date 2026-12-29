(() => {
  const key = 'kartoteka-theme';
  const root = document.documentElement;
  const icon = document.getElementById('site-icon');
  const darkIcon = icon.getAttribute('href');
  const updateIcon = theme => { icon.href = theme === 'light' ? icon.dataset.lightHref : darkIcon; };
  try {
    root.dataset.theme = localStorage.getItem(key) === 'light' ? 'light' : 'dark';
  } catch {
    root.dataset.theme = 'dark';
  }
  updateIcon(root.dataset.theme);

  document.addEventListener('DOMContentLoaded', () => {
    const toggle = document.getElementById('theme-toggle');
    const apply = theme => {
      root.dataset.theme = theme;
      updateIcon(theme);
      const label = theme === 'light' ? 'Включить тёмную тему' : 'Включить светлую тему';
      toggle.setAttribute('aria-label', label);
      toggle.dataset.tooltip = label;
    };

    apply(root.dataset.theme);
    toggle.addEventListener('click', () => {
      const theme = root.dataset.theme === 'light' ? 'dark' : 'light';
      apply(theme);
      try {
        localStorage.setItem(key, theme);
      } catch {
        // The active tab can still change themes when storage is unavailable.
      }
      window.dispatchEvent(new Event('kartoteka:themechange'));
    });
  }, {once: true});
})();
