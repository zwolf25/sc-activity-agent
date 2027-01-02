// Client-side paging for <table data-page="N">, optional filters (<select data-filter="tableId" data-col="i">),
// and closing open Can do pickers on an outside click. The whole table stays in its form, so ticked boxes survive paging.
document.querySelectorAll('table[data-page]').forEach(t => {
  const size = +t.dataset.page, rows = [...t.tBodies[0].rows].filter(r => !r.querySelector('td[colspan]'));
  const filters = t.id ? [...document.querySelectorAll(`select[data-filter="${t.id}"]`)] : [];
  const bar = document.createElement('div'); bar.className = 'pager'; t.after(bar);
  let page = 0;
  const draw = () => {
    const hit = rows.filter(r => filters.every(f => !f.value || r.cells[+f.dataset.col].textContent.trim() === f.value));
    const pages = Math.max(1, Math.ceil(hit.length / size)); page = Math.min(page, pages - 1);
    rows.forEach(r => r.hidden = true); hit.slice(page * size, (page + 1) * size).forEach(r => r.hidden = false);
    bar.replaceChildren();
    if (rows.length && !hit.length) { bar.textContent = 'No matching rows.'; return; }
    if (hit.length <= size) return;
    const mk = (txt, to) => { const b = document.createElement('button'); b.type = 'button'; b.className = 'sm'; b.textContent = txt; b.setAttribute('aria-label', txt + ' page');
      b.disabled = to < 0 || to >= pages; b.onclick = () => { page = to; draw(); }; return b; };
    const info = document.createElement('span'); info.className = 'mono'; info.textContent = `Page ${page + 1} of ${pages} (${hit.length} rows)`;
    bar.append(info, mk('Previous', page - 1), mk('Next', page + 1));
  };
  filters.forEach(f => f.onchange = () => { page = 0; draw(); });
  draw();
});
document.addEventListener('click', e => document.querySelectorAll('details.ms[open]').forEach(d => { if (!d.contains(e.target)) d.open = false; }));
// Unsaved-changes guard: a form with a Save button shows a dot on it after an edit and the browser asks before the page is left.
let dirty = false;
document.querySelectorAll('form').forEach(f => {
  const save = f.querySelector('button.primary'); if (!save || f.closest('dialog')) return;   // a pop-up form is thrown away on Cancel, so it never guards the page
  const mark = () => { dirty = true; save.classList.add('dirty'); };
  f.addEventListener('input', mark); f.addEventListener('change', mark);
  f.addEventListener('submit', () => { dirty = false; });
});
window.addEventListener('beforeunload', e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
// B-143: a settings row names its control after the row title (the first line of the left cell), so a screen reader says
// "Catch cancellations early, checkbox" and not just "checkbox". Rows whose control already has a label or aria-label are left alone.
document.querySelectorAll('.sl').forEach(row => {
  const title = row.firstElementChild && row.firstElementChild.firstChild && row.firstElementChild.firstChild.textContent.trim();
  if (title) row.querySelectorAll('input:not([type=hidden]),select').forEach(i => { if (!i.getAttribute('aria-label') && !(i.labels && i.labels.length)) i.setAttribute('aria-label', title); });
});
// Search boxes with data-auto filter as you type: the form is sent a moment after the last key, and the box keeps the cursor.
document.querySelectorAll('input[data-auto]').forEach(i => {
  let t; i.addEventListener('input', () => { clearTimeout(t); t = setTimeout(() => i.form.requestSubmit(), 350); });
  if (i.value) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); }
});
// Pop-ups are <dialog> elements: a button with data-open="id" opens one, data-close (or a click on the backdrop) closes it.
document.querySelectorAll('[data-open]').forEach(b => b.onclick = () => document.getElementById(b.dataset.open).showModal());
document.querySelectorAll('dialog').forEach(d => {
  d.addEventListener('click', e => { if (e.target === d) d.close(); });
  d.querySelectorAll('[data-close]').forEach(b => b.onclick = () => { d.querySelector('form') && d.querySelector('form').reset(); d.close(); });
});

// Hover text: native title tooltips are slow and flaky, so show our own at once. Cut-off text (.cut, cells, pills) gets its full text.
(()=>{const tip=document.createElement('div');tip.className='tip';tip.hidden=true;document.body.appendChild(tip);let cur=null;
const hide=()=>{tip.hidden=true;cur=null};
document.addEventListener('mouseover',e=>{const t=e.target.closest('[title],[data-tip],.cut,td,summary,h3,.pill');if(!t)return hide();
if(t.title){t.dataset.tip=t.title;t.removeAttribute('title')}
if(!t.dataset.tip&&t.scrollWidth>t.clientWidth)t.dataset.tip=t.textContent.trim();
if(!t.dataset.tip)return hide();if(t===cur)return;cur=t;tip.textContent=t.dataset.tip;tip.hidden=false;
const r=t.getBoundingClientRect(),w=tip.offsetWidth;tip.style.left=Math.max(8,Math.min(r.left,innerWidth-w-8))+'px';tip.style.top=(r.bottom+6+tip.offsetHeight>innerHeight?r.top-tip.offsetHeight-6:r.bottom+6)+'px'});
document.addEventListener('scroll',hide,true);document.addEventListener('mouseleave',hide)})();
