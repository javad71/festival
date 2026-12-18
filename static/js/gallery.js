(() => {
  const filterButtons = [...document.querySelectorAll('.sample-filter-btn')];
  const sampleCards = [...document.querySelectorAll('.sample-card')];
  filterButtons.forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.dataset.sampleFilter;
      filterButtons.forEach((b) => b.classList.toggle('active', b === btn));
      sampleCards.forEach((card) => {
        card.hidden = target !== 'all' && card.dataset.sampleCategory !== target;
      });
    });
  });

  const allItems = [...document.querySelectorAll('.gallery-item')];
  const box = document.getElementById('lightbox');
  if (!allItems.length || !box) return;
  const img = document.getElementById('lightboxImage');
  const caption = document.getElementById('lightboxCaption');
  let visibleItems = allItems;
  let index = 0;

  const refreshVisible = () => {
    visibleItems = allItems.filter((el) => !el.hidden);
    if (!visibleItems.length) visibleItems = allItems;
  };
  const render = () => {
    const item = visibleItems[index];
    if (!item) return;
    img.src = item.dataset.gallerySrc;
    img.alt = item.dataset.galleryTitle || '';
    caption.textContent = [item.dataset.galleryTitle, item.dataset.gallerySubtitle].filter(Boolean).join(' — ');
  };
  const open = (item) => {
    refreshVisible();
    index = Math.max(0, visibleItems.indexOf(item));
    render();
    box.classList.add('open');
    box.setAttribute('aria-hidden', 'false');
    document.body.classList.add('modal-open');
  };
  const close = () => {
    box.classList.remove('open');
    box.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('modal-open');
  };

  allItems.forEach((item) => {
    item.addEventListener('click', () => open(item));
    item.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        open(item);
      }
    });
  });
  document.getElementById('lightboxClose')?.addEventListener('click', close);
  document.getElementById('lightboxPrev')?.addEventListener('click', () => {
    refreshVisible();
    index = (index - 1 + visibleItems.length) % visibleItems.length;
    render();
  });
  document.getElementById('lightboxNext')?.addEventListener('click', () => {
    refreshVisible();
    index = (index + 1) % visibleItems.length;
    render();
  });
  box.addEventListener('click', (e) => {
    if (e.target === box) close();
  });
  document.addEventListener('keydown', (e) => {
    if (!box.classList.contains('open')) return;
    if (e.key === 'Escape') close();
    if (e.key === 'ArrowLeft') document.getElementById('lightboxNext')?.click();
    if (e.key === 'ArrowRight') document.getElementById('lightboxPrev')?.click();
  });
})();
