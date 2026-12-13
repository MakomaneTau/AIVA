(() => {
  const navigation = document.querySelector('#navigation');
  const mobile = window.matchMedia('(max-width: 650px)');
  const updateNavigation = () => { navigation.open = !mobile.matches; };
  updateNavigation();
  mobile.addEventListener('change', updateNavigation);

  document.querySelectorAll('.prose table').forEach((table) => {
    const wrapper = document.createElement('div');
    wrapper.className = 'table-wrap';
    table.before(wrapper);
    wrapper.append(table);
  });

  if (navigator.clipboard?.writeText) {
    document.querySelectorAll('.prose pre').forEach((pre) => {
      const wrapper = document.createElement('div');
      const button = document.createElement('button');
      wrapper.className = 'code-sample';
      button.className = 'copy-button';
      button.type = 'button';
      button.textContent = 'Copy';
      button.setAttribute('aria-label', 'Copy code');
      button.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(pre.textContent);
          button.textContent = 'Copied';
        } catch {
          button.textContent = 'Select code';
        }
        window.setTimeout(() => { button.textContent = 'Copy'; }, 1800);
      });
      pre.before(wrapper);
      wrapper.append(pre, button);
    });
  }

  const dialog = document.querySelector('#search-dialog');
  const openButton = document.querySelector('#open-search');
  const field = document.querySelector('#search-field');
  const results = document.querySelector('#search-results');
  const status = document.querySelector('#search-status');
  const entries = (window.AIVA_SEARCH_INDEX || []).map((entry) => ({
    ...entry,
    titleText: `${entry.page} ${entry.heading}`.toLowerCase(),
    bodyText: entry.text.toLowerCase(),
  }));

  if (!dialog?.showModal || !entries.length) return;

  function search() {
    const query = field.value.trim().toLowerCase();
    const terms = query.split(/\s+/).filter(Boolean);
    results.replaceChildren();
    if (!terms.length) {
      status.textContent = 'Search all Milestone 1 pages.';
      return;
    }

    const matches = entries.map((entry) => {
      let score = terms.every((term) => entry.titleText.includes(term) || entry.bodyText.includes(term)) ? 1 : 0;
      if (score) {
        score += terms.filter((term) => entry.titleText.includes(term)).length * 3;
        score += entry.heading.toLowerCase().includes(query) ? 5 : 0;
      }
      return { entry, score };
    }).filter((match) => match.score).sort((left, right) => right.score - left.score).slice(0, 9);

    status.textContent = matches.length ? `${matches.length} ${matches.length === 1 ? 'result' : 'results'} shown` : 'No matching sections.';
    matches.forEach(({ entry }) => {
      const row = document.createElement('li');
      const link = document.createElement('a');
      const page = document.createElement('small');
      link.href = entry.url;
      link.textContent = entry.heading;
      if (entry.heading !== entry.page) {
        page.textContent = entry.page;
        link.append(page);
      }
      link.addEventListener('click', () => dialog.close());
      row.append(link);
      results.append(row);
    });
  }

  function openSearch() {
    if (dialog.open) return;
    dialog.showModal();
    field.focus();
    field.select();
    search();
  }

  openButton.parentElement.hidden = false;
  openButton.addEventListener('click', openSearch);
  field.addEventListener('input', search);
  field.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') results.querySelector('a')?.click();
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      results.querySelector('a')?.focus();
    }
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== '/' || event.altKey || event.ctrlKey || event.metaKey || dialog.open) return;
    if (event.target.closest('input, textarea, select, [contenteditable="true"]')) return;
    event.preventDefault();
    openSearch();
  });
})();
