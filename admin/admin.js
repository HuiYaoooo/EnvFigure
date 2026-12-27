'use strict'
const $ = (sel) => document.querySelector(sel)
const root = $('#main'),
  dlg = $('#modal')
const svg = {
  plus: 'M12 5v14M5 12h14',
  search: 'M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5',
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  list: 'M3 5h2m4 0h12M3 12h2m4 0h12M3 19h2m4 0h12',
  download: 'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  exit: 'M12 2v10M7 5a9 9 0 1 0 10 0',
  close: 'M6 6l12 12M18 6 6 18',
  clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
  db: 'M3 6c0-5 18-5 18 0S3 11 3 6v12c0 5 18 5 18 0V6M3 12c0 5 18 5 18 0',
  prev: 'M15 6l-6 6 6 6',
  next: 'M9 6l6 6-6 6',
  file: 'M5 3h9l5 5v13H5zM14 3v6h5M8 13h8m-8 4h6',
  image: 'M3 4h18v16H3zM4 17l6-7 4 5 3-3 4 5M17 8h.1',
  lock: 'M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3M12 14v3',
  cloud: 'M7 18a5.5 5.5 0 1 1 .5-11A7 7 0 0 1 20 10a4.5 4.5 0 0 1-2 8Z',
  expand: 'M9 3H3v6m12-6h6v6M3 15v6h6m6 0h6v-6',
}
const icon = (name, n = 18) =>
  `<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${svg[name]}"/></svg>`
const esc = (x) =>
  String(x ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
const link = (url, label) =>
  /^https:\/\//i.test(url)
    ? `<a href="${esc(url)}" target="_blank" rel="noreferrer">${esc(label)}</a>`
    : esc(label)
const textJ = (x) => (x === 'Environmental Science & Technology' ? 'ES&T' : x)
const statusLabels = { pending: '待审核', approved: '已通过', link: '仅链接', withdrawn: '已撤回' }
const badge = (v) => `<span class="status ${esc(v)}">${esc(statusLabels[v])}</span>`
const opts = (rows, val, first) =>
  `<option value="">${esc(first)}</option>` +
  rows
    .map((t) => `<option value="${esc(t)}" ${t === val ? 'selected' : ''}>${esc(textJ(t))}</option>`)
    .join('')
const iconBtn = (name, title, attr = '') =>
  `<button type="button" class="icon" aria-label="${title}" title="${title}" ${attr}>${icon(name)}</button>`
const label = (title, field, value, more = '') =>
  `<label class="field">${title}<input name="${field}" value="${esc(value)}" ${more}></label>`
const size = (n) => (n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.round(n / 1024) + ' KB')
const empty = (title, desc = '', btn = '') =>
  `<div class="empty"><h3>${title}</h3><p>${desc}</p>${btn}</div>`
const head = (title, desc, ops = '') =>
  `<div class="head"><div><h1>${title}</h1><p>${desc}</p></div><div class="row">${ops}</div></div>`
let db,
  tab = 'library',
  mode = 'grid',
  stage = 'pending',
  reviewID,
  initialReview,
  filters = {},
  results,
  query = '',
  journal = '',
  yearFrom = '2018',
  yearTo = String(new Date().getFullYear()),
  limit = '25',
  paperFilters = {},
  cardPage = 1,
  paperPage = 1,
  queue,
  working = false,
  timer,
  exited = false
const rows = () => Object.values(db.figures),
  docs = () => Object.values(db.papers)
const count = (s) => rows().filter((r) => r.status === s).length
const needsAttention = (f) => f.priority === true
const indexed = () => docs().filter((p) => p.index_public === true).length
const selected = new Set()
const pageSize = 24
const years = () =>
  [
    ...new Set(
      docs()
        .map((p) => p.year)
        .filter(Boolean)
        .map(String),
    ),
  ].sort((a, b) => b - a)
function paginate(items, page, key) {
  const pages = Math.max(1, Math.ceil(items.length / pageSize))
  page = Math.min(pages, Math.max(1, page))
  const first = (page - 1) * pageSize
  const controls =
    pages === 1
      ? ''
      : `<div class="pager">
  <button data-${key}="${page - 1}" ${page === 1 ? 'disabled' : ''}>上一页</button>
  <label>第 <select aria-label="选择页码" data-pages="${key}">${Array.from({ length: pages }, (_, i) => `<option value="${i + 1}" ${i + 1 === page ? 'selected' : ''}>${i + 1}</option>`).join('')}</select> / ${pages} 页</label>
  <button data-${key}="${page + 1}" ${page === pages ? 'disabled' : ''}>下一页</button></div>`
  return { page, controls, slice: items.slice(first, first + pageSize) }
}
function toast(msg, err = false) {
  clearTimeout(timer)
  const t = $('#toast')
  ;(dlg.open ? dlg : document.body).append(t)
  t.className = err ? 'error' : ''
  t.textContent = msg
  t.hidden = false
  timer = setTimeout(() => (t.hidden = true), err ? 8500 : 4200)
}
const putBack = () => {
  for (const id of ['#toast', '#busy']) document.body.append($(id))
}
const reviewSnapshot = (form) => JSON.stringify([...new FormData(form)])
function canLeaveReview() {
  const form = $('#reviewForm')
  return !form || reviewSnapshot(form) === initialReview || confirm('审核表单尚未保存。放弃本次修改？')
}
function closeDlg() {
  putBack()
  dlg.close()
  dlg.innerHTML = ''
}
dlg.addEventListener('cancel', (e) => {
  e.preventDefault()
  if (!working && canLeaveReview()) closeDlg()
})
function modal(title, body, narrow = true, actions = '') {
  putBack()
  dlg.className = narrow ? 'narrow' : ''
  dlg.innerHTML = `<div class="dialoghead"><h2>${title}</h2><div class="row">${actions}${iconBtn('close', '关闭', 'data-do="close"')}</div></div>${body}`
  if (!dlg.open) dlg.showModal()
  dlg.scrollTop = 0
}
async function fetchOK(path, options) {
  const r = await fetch(path, options)
  if (!r.ok) {
    const error = new Error((await r.json()).error || '操作未完成')
    error.http = r.status
    throw error
  }
  return r
}
async function task(desc, fn) {
  if (working) return
  working = true
  const busy = $('#busy')
  ;(dlg.open ? dlg : document.body).append(busy)
  $('#busytext').textContent = desc
  busy.hidden = false
  try {
    await fn()
  } catch (err) {
    toast(err.message === 'Failed to fetch' ? '无法连接管理台，请确认服务正在运行。' : err.message, true)
  } finally {
    busy.hidden = true
    working = false
  }
}
async function post(path, body = {}) {
  const r = await fetchOK(path, {
    method: 'POST',
    headers: {
      'X-EnvFigure': '1',
      'X-Revision': String(db.revision),
      'Content-Type': body instanceof File ? 'application/octet-stream' : 'application/json',
    },
    body: body instanceof File ? body : JSON.stringify(body),
  })
  const resp = await r.json()
  if (resp.state) db = resp.state
  else {
    db.revision = resp.revision
    db.dirty = resp.dirty
  }
  return resp.result
}
function go(x, reset = true) {
  tab = x
  if (reset) {
    filters = {}
    cardPage = 1
    window.scrollTo(0, 0)
  }
  render()
}
const collectBtn = `<button class="solid" data-tab="papers">${icon('plus')}采集文献</button>`
const exportBtn = `<button data-do="export">${icon('download')}导出图库</button>`
const previewBtn =
  '<a class="local-preview" href="/preview" target="_blank" rel="noopener" title="查看本次会话中的配图，包含待审图">本地预览</a>'
function render() {
  $('#todo').textContent = count('pending')
  $('#mode').innerHTML =
    icon(db.cloud ? 'cloud' : 'clock', 16) +
    (db.cloud ? '云端目录' : db.startup_bundle ? '本批工作包' : '临时会话') +
    (db.dirty ? ' · 未保存' : '')
  $('#mode').title = db.cloud ? '需主动保存到云端' : '退出后更改会丢失，可手动下载工作包'
  $('#exit').innerHTML = icon('exit')
  document
    .querySelectorAll('nav button')
    .forEach((b) => b.classList.toggle('active', tab === b.dataset.tab))
  if (tab === 'papers') return papersPage()
  if (tab === 'settings') return settings()
  const journals = [
    ...new Set(
      docs()
        .map((p) => p.journal)
        .filter(Boolean),
    ),
  ]
  const types = [
    ...new Set(
      rows()
        .map((f) => f.kind)
        .filter(Boolean),
    ),
  ]
  const title =
    tab === 'review'
      ? head('版权审核', '待审核的图片不会导出。点开图片查看存疑原因、核对建议和审核记录。', exportBtn)
      : head(
          '环境科学论文图库',
          `<b>${journals.length}</b> 种期刊　·　<b>${docs().length}</b> 篇论文　·　<b>${rows().length}</b> 张配图`,
          previewBtn + exportBtn + collectBtn,
        )
  root.innerHTML =
    title +
    (tab === 'review'
      ? `<div class="tabs">${Object.entries(statusLabels)
          .map(
            ([v, t]) =>
              `<button data-stage="${v}" class="${stage === v ? 'active' : ''}">${t}　${count(v)}</button>`,
          )
          .join(
            '',
          )}${stage === 'pending' ? `<button data-do="priority" aria-pressed="${!!filters.priority}" class="${filters.priority ? 'active' : ''}">优先复核　${rows().filter((f) => f.status === 'pending' && needsAttention(f)).length}</button>` : ''}</div>`
      : '') +
    `
 <div class="filters">
 <label class="search">${icon('search', 19)}<input id="keyword" aria-label="在图库内搜索" type="search" placeholder="图名、主题、论文、作者或 DOI" value="${esc(filters.q)}"></label>
 <select id="journals" aria-label="按期刊筛选">${opts(journals, filters.j, '全部期刊')}</select>
 <select id="years" aria-label="按年份筛选">${opts(years(), filters.year, '全部年份')}</select>
 <select id="types" aria-label="按图片类型筛选">${opts(types, filters.k, '全部图形')}${rows().some((f) => !f.kind) ? '<option value="_" ' + (filters.k === '_' ? 'selected' : '') + '>待分类</option>' : ''}</select>
 <select id="topics" aria-label="按论文主题筛选">${opts(db.topics, filters.topic, '全部主题')}</select>
 <div class="view">${iconBtn('grid', '网格视图', 'data-view="grid"')}${iconBtn('list', '列表视图', 'data-view="list"')}</div></div>
 <div id="matched"></div><div id="cards"></div><div id="cardPager"></div>`
  for (const [id, key] of Object.entries({
    keyword: 'q',
    journals: 'j',
    years: 'year',
    types: 'k',
    topics: 'topic',
  })) {
    $('#' + id)[id === 'keyword' ? 'oninput' : 'onchange'] = (e) => {
      filters[key] = e.target.value
      cardPage = 1
      cards()
    }
  }
  cards()
}
function filtered() {
  return rows().filter((f) => {
    const p = db.papers[f.doi]
    return (
      (tab !== 'review' || f.status === stage) &&
      (!filters.priority || needsAttention(f)) &&
      (!filters.j || p.journal === filters.j) &&
      (!filters.year || String(p.year) === filters.year) &&
      (!filters.k || (f.kind || '_') === filters.k) &&
      (!filters.topic || p.topics?.includes(filters.topic)) &&
      [
        f.title,
        f.title_en,
        f.label,
        p.authors,
        f.doi,
        p.title,
        p.journal,
        p.year,
        textJ(p.journal),
        f.kind,
        ...(tab === 'review' ? [f.warning, p.screening, f.note, f.credit, f.reviewer] : []),
        ...(p.topics || []),
      ]
        .join(' ')
        .toLowerCase()
        .includes((filters.q || '').trim().toLowerCase())
    )
  })
}
function meta(p, f) {
  return `<span class="meta"><b>${esc(textJ(p.journal))}</b><i>·</i>${esc(p.year || '年份待核')}${f ? '<i>·</i>' + esc(f.label) : ''}</span>`
}
function byPaper(items) {
  const bins = new Map()
  for (const item of items) {
    if (!bins.has(item.doi)) bins.set(item.doi, [])
    bins.get(item.doi).push(item)
  }
  return bins
}
function series(id) {
  const doi = db.figures[id].doi
  return rows()
    .filter((f) => f.doi === doi)
    .sort((a, b) => {
      const extra = (f) => (/^(Extended|Supp)/i.test(f.label) ? 1 : 0)
      return extra(a) - extra(b) || a.label.localeCompare(b.label, 'en', { numeric: true })
    })
}
function representative(group) {
  const eligible = group.filter((f) => ['approved', 'pending'].includes(f.status))
  const pool = eligible.length ? eligible : group
  const id = db.papers[pool[0].doi].cover_id
  return (
    pool.find((f) => f.id === id) ||
    pool.find((f) => /^fig(?:ure)?[. ]*1[.]?$/i.test(f.label)) ||
    pool[0]
  )
}
function cards() {
  const matches = filtered(),
    groups = byPaper(matches),
    all = byPaper(rows())
  const library = tab === 'library'
  const batch = paginate(
    library ? [...groups.values()].map(representative) : matches,
    cardPage,
    'cardpage',
  )
  cardPage = batch.page
  const items = batch.slice
  const hasFilter = Object.values(filters).some(Boolean)
  $('#matched').innerHTML =
    hasFilter || batch.controls
      ? `<div class="between controls"><div class="row"><p>${hasFilter ? '匹配' : '共'} ${groups.size} 篇论文 · ${matches.length} 张配图</p>${hasFilter ? '<button class="link" data-do="reset">清除筛选</button>' : ''}</div>${batch.controls}</div>`
      : ''
  $('#cardPager').innerHTML = batch.controls
  document
    .querySelectorAll('[data-view]')
    .forEach((b) => b.classList.toggle('selected', b.dataset.view === mode))
  const el = $('#cards')
  el.className = items.length ? mode + (library ? ' grouped' : '') : ''
  el.innerHTML =
    items
      .map(
        (f) => `<button class="card" data-review="${esc(f.id)}" title="查看并审核 · ${esc(f.title)}">
 <span class="art"><img loading="lazy" src="/thumb/${esc(f.id)}?v=${esc(f.sha256)}" alt="${esc(f.title)}"></span>
 <span class="cardbody">${meta(db.papers[f.doi], f)}<span class="cardtitle">${esc(f.title)}</span>
 ${library ? `<span class="papername">${esc(db.papers[f.doi].title)}</span>` : ''}
 <span class="between"><span class="kind">${esc(f.kind || '待分类')}</span>${library ? `<span class="total">${icon('image', 15)} 共 ${all.get(f.doi).length} 张</span>` : f.status === 'pending' && needsAttention(f) ? '<span class="status pending">优先复核</span>' : badge(f.status)}</span></span></button>`,
      )
      .join('') ||
    empty(
      hasFilter ? '没有匹配的配图' : '这里还没有配图',
      hasFilter ? '尝试其他关键词或放宽筛选条件。' : '',
      hasFilter ? '<button data-do="reset">清除筛选</button>' : collectBtn,
    )
}
function papersPage() {
  const journals = [
    ...new Set(
      docs()
        .map((p) => p.journal)
        .filter(Boolean),
    ),
  ]
  const all = [...new Set([...db.journals, ...journals])]
  const max = new Date().getFullYear()
  const yearAttr = `type="number" min="1000" max="${max}" step="1" placeholder="不限"`
  root.innerHTML =
    head('文献采集', '按 DOI、标题关键词或期刊检索 Crossref，收录后可选择多篇论文依次提图。') +
    `<form id="searchForm" class="stack"><div class="filters retrieval">
    <label class="field term">标题关键词或 DOI<input type="search" name="query" maxlength="300" value="${esc(query)}" placeholder="例如 plastic waste trade 或 10.1038/s41467-020-20741-9" aria-label="检索文献"></label>
    <label class="field journalChoice">期刊<select name="journal" aria-label="检索期刊">${opts(all, journal, '全部期刊')}</select></label>
    ${label('起始年份', 'year_from', yearFrom, yearAttr)}
    ${label('结束年份', 'year_to', yearTo, yearAttr)}
    <label class="field">检索上限<select name="limit">${['10', '25', '50'].map((n) => `<option value="${n}" ${n === limit ? 'selected' : ''}>${n} 篇</option>`).join('')}</select></label>
    <button class="solid">${icon('search', 16)}检索文献</button></div>
    <p class="small">输入完整 DOI 时忽略期刊和年份。每批最多 50 篇，已有 DOI 自动跳过。</p></form>
    <div id="matches"></div>
    <section id="collection"><h2 class="section">已收录文献　<small>${docs().length} 篇 · 公开索引 ${indexed()} 篇</small></h2>
    <p class="small index-tip">勾选「收进公开索引」只导出论文书目信息，不会发布图片。取消勾选不会撤回已有的图片审批或仅链接设置。</p>
    <div class="filters paper-filters">
    <label class="search">${icon('search')}<input id="paperQuery" type="search" value="${esc(paperFilters.q)}" aria-label="搜索已收录文献" placeholder="论文、作者、主题或 DOI"></label>
    <select id="paperJournal" aria-label="文献期刊">${opts(journals, paperFilters.j, '全部期刊')}</select>
    <select id="paperYear" aria-label="文献年份">${opts(years(), paperFilters.year, '全部年份')}</select>
    <select id="paperTopic" aria-label="文献主题">${opts(db.topics, paperFilters.topic, '全部主题')}</select>
    <select id="paperStatus" aria-label="配图情况">${opts(['本地文献', '文章许可为 CC BY 4.0', '有配图', '无配图', '可提图且无图', '有待审图', '已通过配图', '仅链接', '已入公开索引', '未入公开索引'], paperFilters.status, '全部状态')}</select>
    </div>
    <div id="collectionResults"></div></section>
    ${db.links.length ? '<h2 class="section">延伸阅读 · 仅链接</h2>' + db.links.map((l) => link(l.url, l.title)).join('<br>') : ''}`
  if (results !== undefined)
    $('#matches').innerHTML =
      `<div class="between section"><h2>检索结果　<small>${results.length} 篇</small></h2><div class="row">
 <button data-do="clearResults">收起结果</button>${results.some((p) => !db.papers[p.doi]) ? '<button class="solid" data-do="collectAll">收录全部新文献</button>' : ''}</div></div>` +
      (results.map((p) => paperRow(p, true)).join('') ||
        empty('没有检索结果', '可尝试更短的英文关键词或放宽年份限制。'))
  for (const [id, key] of Object.entries({
    paperQuery: 'q',
    paperJournal: 'j',
    paperYear: 'year',
    paperTopic: 'topic',
    paperStatus: 'status',
  })) {
    $('#' + id)[id === 'paperQuery' ? 'oninput' : 'onchange'] = (e) => {
      paperFilters[key] = e.target.value
      selected.clear()
      paperPage = 1
      collection()
    }
  }
  collection()
}
function filterPapers(grouped) {
  const { q, j, year, topic, status } = paperFilters
  const terms = (q || '').toLowerCase().trim().split(/\s+/)
  return docs().filter((p) => {
    const items = grouped.get(p.doi) || []
    if (
      (j && p.journal !== j) ||
      (year && year !== String(p.year)) ||
      (topic && !p.topics?.includes(topic))
    )
      return false
    if (
      (status === '本地文献' && p.localSelection !== true) ||
      (status === '文章许可为 CC BY 4.0' && p.license !== 'CC BY 4.0') ||
      (status === '有配图' && !items.length) ||
      (status === '已入公开索引' && !p.index_public) ||
      (status === '未入公开索引' && p.index_public) ||
      (status === '无配图' && items.length) ||
      (status === '可提图且无图' && (p.link_only || items.length)) ||
      (status === '有待审图' && !items.some((f) => f.status === 'pending')) ||
      (status === '已通过配图' && !items.some((f) => f.status === 'approved')) ||
      (status === '仅链接' && !p.link_only && !items.some((f) => f.status === 'link'))
    )
      return false
    const fields = [p.title, p.authors, p.doi, p.journal, textJ(p.journal), p.year, ...(p.topics || [])]
      .join(' ')
      .toLowerCase()
    return terms.every((word) => fields.includes(word))
  })
}
function collection() {
  const groups = byPaper(rows())
  const matches = filterPapers(groups)
  const batch = paginate(matches, paperPage, 'paperpage')
  paperPage = batch.page
  const selectable = batch.slice.filter((p) => !p.link_only)
  const allMarked = selectable.length && selectable.every((p) => selected.has(p.doi))
  $('#collectionResults').innerHTML = `
   <div class="between controls"><div class="row"><p>匹配 ${matches.length} 篇</p>${Object.values(paperFilters).some(Boolean) ? '<button class="link" data-do="clearPaperFilters">清除筛选</button>' : ''}</div>${batch.controls}</div>
   ${
     selectable.length || selected.size
       ? `<div class="row batch-actions">
    <label class="check"><input type="checkbox" id="selectPage" ${allMarked ? 'checked' : ''} ${selectable.length ? '' : 'disabled'}>本页全选</label>
    <button class="solid" data-do="autoSelected" id="batchStart" ${selected.size ? '' : 'disabled'}>批量提图（${selected.size}）</button>
    <button class="link" data-do="unmark" id="batchClear" ${selected.size ? '' : 'disabled'}>取消选择</button>
    <span class="small">可跨页选择，修改筛选时会清空选择。仅链接论文不参与提图。</span>
   </div>`
       : ''
   }
   ${batch.slice.map((p) => paperRow(p, false, groups.get(p.doi) || [])).join('') || empty(docs().length ? '没有匹配的文献' : '暂无文献', docs().length ? '请调整筛选条件。' : '从上方检索并加入文献。')}
   ${batch.controls}`
  if ($('#selectPage'))
    $('#selectPage').indeterminate = !allMarked && selectable.some((p) => selected.has(p.doi))
}
function paperRow(p, hit, items = []) {
  const id = esc(p.doi)
  const num = items.length
  const checkbox =
    hit || p.link_only
      ? ''
      : `<input type="checkbox" data-pick="${id}" aria-label="选择论文 ${id}" ${selected.has(p.doi) ? 'checked' : ''}>`
  const tags =
    !hit && p.topics?.length ? `<span class="paper-tags">${p.topics.map(esc).join(' · ')}</span>` : ''
  const info = hit
    ? ''
    : `<span>${num} 张配图${num ? ' · 待审 ' + items.filter((f) => f.status === 'pending').length : ''}</span>${tags}`
  return `<div class="paper">${checkbox}<div class="info">${meta(p)}<h3>${esc(p.title)}</h3>
    <div class="small">${link(p.url, p.doi)}<span>${esc(p.license || '许可待核实')}</span>${info}</div>
    ${!hit && p.screening ? `<p class="small screening">${esc(p.screening)}</p>` : ''}
    ${hit ? '' : `<label class="check index-choice"><input type="checkbox" data-index-doi="${id}" ${p.index_public ? 'checked' : ''} aria-label="收进公开索引 ${id}">收进公开索引</label>`}</div>
    <div class="actions">${
      hit
        ? db.papers[p.doi]
          ? '<span class="kind">已收录</span>'
          : `<button data-collect="${id}">加入文献库</button>`
        : `${num ? '' : `<button data-paperlink="${id}">${p.link_only ? '取消仅链接' : '仅链接'}</button>`}${p.link_only ? '' : `<button class="solid" data-auto="${id}">${icon('image', 16)}自动提图</button><button data-upload="${id}">导入文件</button>`}${num ? `<button class="link" data-find="${id}">查看配图</button>` : ''}`
    }</div></div>`
}
function changePage(key, page) {
  if (key === 'cardpage') {
    cardPage = page
    cards()
    $('#matched').scrollIntoView({ block: 'start' })
  } else {
    paperPage = page
    collection()
    $('#collection').scrollIntoView({ block: 'start' })
  }
}
document.addEventListener('change', (e) => {
  const input = e.target
  if (input.dataset.indexDoi && db) {
    const doi = input.dataset.indexDoi,
      enabled = input.checked
    input.checked = !!db.papers[doi].index_public
    return task('正在更新公开索引…', async () => {
      await post('/index', { doi, enabled })
      render()
      toast(enabled ? '书目将随下次公开导出收进索引' : '下次导出将移出索引，图片审核和仅链接设置不变')
    })
  }
  if (working || !db) return
  if (input.dataset.pages) return changePage(input.dataset.pages, Number(input.value))
  if (input.id !== 'selectPage' && !input.dataset.pick) return
  const picks = [...document.querySelectorAll('[data-pick]')]
  for (const item of input.id === 'selectPage' ? picks : [input]) {
    item.checked = input.checked
    if (item.checked) selected.add(item.dataset.pick)
    else selected.delete(item.dataset.pick)
  }
  $('#selectPage').checked = picks.length > 0 && picks.every((p) => p.checked)
  $('#selectPage').indeterminate = picks.some((p) => p.checked) && !$('#selectPage').checked
  $('#batchStart').textContent = '批量提图（' + selected.size + '）'
  $('#batchStart').disabled = $('#batchClear').disabled = !selected.size
})

async function runQueue() {
  const ids = [...selected].filter((doi) => db.papers[doi] && !db.papers[doi].link_only)
  if (!ids.length || working) return
  working = true
  queue = { stop: false }
  modal(
    '批量自动提图',
    `<div class="form">
    <p>逐篇核实开放许可并取图。新增配图全部进入待审核，不会自动发布。</p>
    <progress id="batchProgress" max="${ids.length}" value="0" aria-label="提图进度"></progress>
    <h3 id="batchSummary" role="status"></h3>
    <p class="small" id="batchCurrent"></p>
    <div id="batchLog" aria-label="逐篇处理记录"></div>
    <div class="formfoot" id="batchActions"><button data-do="stopBatch">本篇完成后停止</button></div>
  </div>`,
  )
  $('.dialoghead button[data-do="close"]').disabled = true
  let done = 0,
    failed = 0,
    added = 0
  const summary = () => {
    $('#batchSummary').textContent =
      `已处理 ${done} / ${ids.length} 篇 · 新增 ${added} 张 · 失败 ${failed} 篇`
    $('#batchProgress').value = done
  }
  summary()
  let synced = true
  try {
    for (const doi of ids) {
      if (queue.stop) break
      $('#batchCurrent').textContent = '正在核验并提取 ' + doi
      const event = document.createElement('p')
      try {
        const r = await post('/auto', { doi, compact: true })
        event.textContent = `${doi}　新增 ${r.added} 张，跳过重复 ${r.skipped.length} 张`
        selected.delete(doi)
        added += r.added
      } catch (err) {
        event.className = 'dangertext'
        event.textContent =
          doi + '　' + (err.message === 'Failed to fetch' ? '管理台连接中断，请刷新核对。' : err.message)
        failed++
        if (err.http !== 400 || /其他页面更新|达到|上限。请先保存|过于频繁/.test(err.message))
          queue.stop = true
      }
      done++
      $('#batchLog').prepend(event)
      summary()
    }
  } finally {
    try {
      db = await (await fetchOK('/state')).json()
      for (const doi of selected) if (!db.papers[doi] || db.papers[doi].link_only) selected.delete(doi)
      render()
    } catch {
      synced = false
    }
    const finish = done === ids.length ? '处理完成。' : '已停止。'
    $('#batchCurrent').textContent = synced
      ? finish + (selected.size ? '失败或未处理的论文仍保持选中。' : '') + '退出前请下载工作包备份。'
      : '无法同步目录，请先刷新管理台核对处理结果。'
    $('#batchActions').innerHTML =
      '<button data-do="close">返回文献库</button>' +
      (synced && added
        ? '<button class="solid" data-tab="review" data-stage-start="1">前往审核</button>'
        : '')
    $('.dialoghead button[data-do="close"]').disabled = false
    working = false
    queue = null
  }
}
function uploaded(doi, replaceID = '') {
  modal(
    replaceID ? '校正待审图片' : '导入文件',
    `<form class="form" id="uploadForm"><p>${esc(db.papers[doi].title)}</p><input name="doi" type="hidden" value="${esc(doi)}">
 ${replaceID ? `<input type="hidden" name="replace" value="${esc(replaceID)}"><div class="hint amber">校正 ${esc(db.figures[replaceID].label)} 将替换本次会话中的原图，保留图号和标题，重置授权信息。未保存的表单修改会丢失。</div>` : ''}
 <label class="field">${replaceID ? '选择校正后的图片' : '论文 PDF 或单张配图'}<input required name="file" type="file" accept="${replaceID ? '' : '.pdf,'}.png,.jpeg,.jpg,.webp"></label>
 <p class="small">PDF 上限 48 MB，自动按图注提取。扫描件或裁切不完整时可补充 PNG、JPEG、WebP 图片，单图上限 32 MB。</p>
 <div class="two" id="imageInfo" style="display:none">${label('原文图号', 'label', '', 'placeholder="Fig. 1" maxlength="90"')}${label('PDF 页码（选填）', 'page', '', 'type="number" min="1" max="9999"')}</div>
 <label class="check"><input type="checkbox" required>已核对文件与这篇论文一致，并有权处理该文件。</label>
 <div class="formfoot"><button class="solid">${replaceID ? '确认校正并重新待审' : '提取并加入待审'}</button></div></form>`,
  )
  const form = $('#uploadForm')
  if (replaceID) {
    form.elements.label.value = db.figures[replaceID].label
    form.elements.label.readOnly = true
    form.elements.page.value = db.figures[replaceID].page || ''
  }
  form.elements.file.onchange = () => {
    const isImage = !/\.pdf$/i.test(form.elements.file.value)
    $('#imageInfo').style.display = isImage ? 'grid' : 'none'
    form.elements.label.required = isImage
  }
}
function showImport(r, doi) {
  if (dlg.open) closeDlg()
  stage = 'pending'
  selected.delete(doi)
  cardPage = 1
  filters = { q: doi }
  go('library', false)
  window.scrollTo(0, 0)
  const notes = [`新增 ${r.added} 张待审图`, `跳过 ${r.skipped.length} 张重复图`]
  if (r.similar) notes.push(r.similar + ' 张需比对相似图')
  toast(notes.join(' · '))
}
function review(id) {
  if (id === reviewID && $('#reviewForm')) return
  if (!canLeaveReview()) return
  reviewID = id
  const f = db.figures[id],
    p = db.papers[f.doi],
    imgs = series(id),
    cover = representative(imgs)
  const title = `配图审核　${imgs.indexOf(f) + 1} / ${imgs.length}　${badge(f.status)}`
  const actions =
    imgs.length > 1
      ? iconBtn('prev', '上一张', 'data-step="-1"') + iconBtn('next', '下一张', 'data-step="1"')
      : ''
  const choices = [
    ['', '待核实或其他许可'],
    ['CC BY 4.0', 'CC BY 4.0'],
    ['CC0 1.0', 'CC0 1.0'],
  ]
  const rights = [...new Set([p.copyright, p.license_text, p.rights_text].filter(Boolean))]
  const canAdvance =
    tab === 'review' &&
    stage === 'pending' &&
    f.status === 'pending' &&
    filtered().length > 1 &&
    filtered().some((row) => row.id === id)
  modal(
    title,
    `<div class="detail">
 <div class="visual">
 <div class="between">${meta(p, f)}<div class="row">${f.status === 'pending' ? '<button type="button" class="link" data-do="correct">校正图片</button>' : ''}</div>${iconBtn('expand', '放大图片', 'data-do="zoom"')}</div>
 <img id="reviewPreview" decoding="async" src="/image/${esc(id)}" alt="${esc(f.title)}" data-do="zoom">
 <div class="film" aria-label="同篇论文配图">${imgs.map((i) => `<button type="button" class="${i.id === id ? 'current' : ''}" data-review="${esc(i.id)}" title="${esc(i.label)} · ${esc(i.title)} · ${statusLabels[i.status]}"><img decoding="async" loading="lazy" src="/thumb/${esc(i.id)}" alt="${esc(i.label)}"><span>${i.id === cover.id ? '代表图' : esc(i.label.replace('Extended Data ', 'ED '))}</span></button>`).join('')}</div>
 <div class="small">原图 ${esc(f.width)} × ${esc(f.height)} px　·　预览 <span id="previewPixels"></span>${size(f.preview_bytes)}　·　缩略图 ${size(f.thumb_bytes)}${f.page ? '　·　PDF 第 ' + esc(f.page) + ' 页' : ''}</div>
 <h3>${esc(p.title)}</h3><p>${esc(p.authors)}</p>
 <div class="row small">${link(p.url, p.doi)} ${p.landing ? link(p.landing, '论文页面') : ''} ${p.xml ? link(p.xml, '原文 XML') : ''} ${link(f.source, f.source ? '图像来源' : '')}</div>
 <div class="hint notice">
 <strong>原文许可</strong>　${p.license_url ? link(p.license_url, p.license || '查看许可') : esc(p.license || '待核实')}
 ${p.published ? ' · ' + esc(p.published) : ''}
 ${p.screening ? '<div>初筛记录　' + esc(p.screening) + '</div>' : ''}
 ${rights.length ? '<details><summary>许可原文及署名</summary>' + rights.map((line) => '<p>' + esc(line) + '</p>').join('') + '</details>' : ''}
 <div class="small">请核对图内署名、图注和第三方素材。初筛结果不代替逐图审核。</div>
 </div>
 ${f.caption ? `<details open><summary>原文图注</summary><p class="caption">${esc(f.caption)}</p></details>` : ''}
 ${f.status === 'pending' && f.warning ? `<p class="hint amber notice">${esc(f.warning)}</p>` : ''}
 ${
   f.similar?.length
     ? '<div class="hint amber notice">相似候选，请核对后决定是否保留。' +
       f.similar
         .filter((v) => db.figures[v])
         .map(
           (v) =>
             `<button type="button" class="link" data-review="${esc(v)}">${esc(db.figures[v].title)}</button>`,
         )
         .join('') +
       '</div>'
     : ''
 }
 <details><summary>审核记录（${f.history.length}）</summary>${f.history
   .slice()
   .reverse()
   .map(
     (h) =>
       `<p>${esc(h.time)} · ${esc(h.reviewer)} · ${esc(statusLabels[h.status])}<br>${esc(h.note)}</p>`,
   )
   .join('')}</details></div>
 <form class="form" id="reviewForm">
 <label class="check"><input type="checkbox" name="cover" ${p.cover_id === id ? 'checked' : ''}>指定为本篇代表图（公开展示需审核通过）</label>
 ${label('中文图名', 'title', f.title, 'maxlength="500"')}
 ${label('英文图名', 'title_en', f.title_en, 'maxlength="500" lang="en"')}
 <fieldset class="paper-topics">
 <legend>论文主题（可多选，同篇配图共享）</legend>
 <div class="row">${db.topics
   .map(
     (topic) =>
       `<label class="check"><input type="checkbox" name="topics" value="${esc(topic)}" ${p.topics?.includes(topic) ? 'checked' : ''}>${esc(topic)}</label>`,
   )
   .join('')}
 <button class="link" type="button" data-do="clearTopics">清空主题</button></div>
 </fieldset>
 <div class="two"><label class="field">图片类型<select name="kind">${opts(db.types, f.kind, '请选择')}</select></label>
 <label class="field">图片许可<select name="license">${choices.map(([val, txt]) => `<option value="${val}" ${val === f.license ? 'selected' : ''}>${txt}</option>`).join('')}</select></label></div>
 ${label('原作者署名与其他致谢', 'credit', f.credit, 'maxlength="3000"')}
 ${label('原文版权声明（如有，随图展示）', 'copyright_notice', f.copyright_notice || '', 'maxlength="1000"')}
 ${label('授权依据链接', 'evidence', f.evidence, 'type="url" placeholder="https://"')}
 ${label('图片处理说明', 'changes', f.changes)}
 <div class="two">${label('审核人', 'reviewer', f.reviewer?.startsWith('Codex') ? '' : f.reviewer, 'placeholder="姓名或缩写"')}
 <label class="field">处理结果<select name="status">${Object.entries(statusLabels)
   .map(([v, t]) => `<option value="${v}" ${f.status === v ? 'selected' : ''}>${t}</option>`)
   .join('')}</select></label></div>
 ${label('审核备注（仅内部）', 'note', f.note)}
 <label class="check"><input type="checkbox" name="verified">已逐图核实授权、第三方说明、图号和组图完整性。选择「已通过」时必须勾选。</label>
 <p class="small">仅支持核实后的 CC BY 4.0 或 CC0 1.0 公开导出。仅链接只保留原文入口。撤回只影响之后的导出。</p>
 <div class="formfoot"><button type="button" data-do="close">取消</button><button class="solid">保存审核</button>${canAdvance ? '<button data-next="true">保存并审下一张</button>' : ''}</div>
 </form></div>`,
    false,
    actions,
  )
  initialReview = reviewSnapshot($('#reviewForm'))
  const preview = $('#reviewPreview')
  const pixels = $('#previewPixels')
  if (preview?.addEventListener) {
    const describe = () => {
      pixels.textContent = preview.naturalWidth
        ? `${preview.naturalWidth} × ${preview.naturalHeight} px / `
        : '载入失败 · '
    }
    if (preview.complete) describe()
    else {
      preview.addEventListener('load', describe, { once: true })
      preview.addEventListener('error', describe, { once: true })
    }
  }
  const focus = $('.film .current')
  if (focus) focus.parentNode.scrollLeft = focus.offsetLeft - focus.parentNode.offsetLeft - 120
}
function settings() {
  const total = rows().reduce((n, r) => n + r.preview_bytes + r.thumb_bytes, 0)
  root.innerHTML =
    head(
      '数据管理',
      `${docs().length} 篇论文　·　${rows().length} 张配图　·　双尺寸 WebP 合计 ${size(total)}`,
    ) +
    `
 <div class="panel">
 <section class="box"><h2>${icon('db', 22)}${db.cloud ? '私有云端 · 版本 ' + db.version : db.startup_bundle ? '本批工作包' : '临时会话'}</h2>
 <p>${db.cloud ? '修改暂存于当前会话。主动保存后，工作目录和压缩图片将上传到已配置的 Supabase 私有项目，原始 PDF 不会上传。' : '没有连接云端。管理台不创建本地数据库。修改暂存于本次会话，退出前请下载新工作包，下次选择「恢复工作包」继续。'}</p>
 ${db.cloud ? '<button class="solid" data-do="cloud">保存到云端</button>' : '<div class="hint">如需跨设备管理，可按 README 连接已有的 Supabase 私有项目。</div>'}
 <p class="small">关闭所有管理页后约 15 分钟自动停止服务。也可以立即退出。</p>
 <button data-do="exit">${icon('exit')}退出管理台</button></section>
 <section class="box"><h2>${icon('lock', 21)}私有工作包</h2>
 <p>包含全部文献、待审和已撤回图片、审核记录及内部备注。下载后可在下次打开时恢复。请妥善保管，不要作为公开图库分享。</p>
 <div class="row"><button data-do="backup">${icon('download')}下载工作包</button>${db.cloud ? '' : '<button data-do="restore">恢复工作包</button><input hidden type="file" id="restoreInput" accept=".zip">'}</div>
 <p class="small">${db.startup_bundle ? '本次从「本批工作包.zip」载入，修改不会覆盖原件。' : ''}每次下载生成一份独立 ZIP，恢复前请核对版本。</p>
 ${
   db.cloud
     ? ''
     : `<hr>
 <p>合并新批次时，按 DOI 跳过已收录的整篇论文，保留当前审核。新增配图全部待审，新论文默认不加入公开索引。</p>
 <div class="row"><button data-do="merge">${icon('plus')}合并工作包</button><input hidden type="file" id="mergeInput" accept=".zip">
 <span class="small">建议先下载当前工作包备份。</span></div>`
 }
 </section>
 <section class="box"><h2>${icon('image', 22)}公开图库包</h2>
 <p>已选 ${indexed()} 篇论文进入公开索引，另有 ${count('approved')} 张图已通过审核。书目与配图单独管理，只有逐图通过审核的配图才可导出。</p>
 ${exportBtn}</section>
 <section class="box"><h2>${icon('file', 22)}来源与处理</h2>
 <p>已收录 ${docs().length} 篇论文，其中 ${byPaper(rows()).size} 篇有配图。待审 ${count('pending')} 张，通过 ${count('approved')} 张，仅链接 ${count('link')} 张，撤回 ${count('withdrawn')} 张。</p>
 <p>新增图按论文 DOI、图号和像素内容去重；相似图片保留并提示人工比对。公开导出不会改变线上版本。</p>
 <div class="small">${link('https://creativecommons.org/licenses/by/4.0/', 'CC BY 4.0')}　${link('https://creativecommons.org/publicdomain/zero/1.0/', 'CC0 1.0')}</div></section>
 </div>`
  if ($('#mergeInput'))
    $('#mergeInput').onchange = async (e) => {
      const file = e.target.files[0]
      e.target.value = ''
      if (
        !file ||
        db.cloud ||
        !confirm(
          `将「${file.name}」合并到当前目录？\n\n建议先下载当前工作包备份。仅合并可信来源的私有工作包。\n\n按 DOI 整篇跳过重复论文，保留当前审核记录。新增图片全部待审，新论文默认不加入公开索引。`,
        )
      )
        return
      await task('正在核验并合并工作包…', async () => {
        const result = await post('/merge', file)
        results = undefined
        paperFilters = {}
        paperPage = 1
        selected.clear()
        stage = 'pending'
        render()
        modal(
          '工作包合并完成',
          `<div class="form">
        <p>新增 ${esc(result.added_papers)} 篇论文和 ${esc(result.added_figures)} 张待审图片，按 DOI 跳过 ${esc(result.skipped_papers)} 篇重复论文。</p>
        <p class="hint">原有审核记录已保留。新增论文默认不加入公开索引。请下载合并后的工作包以保留更改。</p>
        <div class="formfoot"><button data-do="close">返回</button><button data-tab="review" data-stage-start="1">前往审核</button><button class="solid" data-do="backup">下载工作包</button></div>
        </div>`,
        )
      })
    }
  if ($('#restoreInput'))
    $('#restoreInput').onchange = async (e) => {
      const file = e.target.files[0]
      e.target.value = ''
      if (
        !file ||
        !confirm('仅打开自己信任的私有工作包。恢复将替换当前会话，包括未保存的更改，确定继续吗？')
      )
        return
      await task('核对工作包…', async () => {
        await post('/restore', file)
        results = undefined
        paperFilters = {}
        paperPage = 1
        selected.clear()
        go('library')
        toast('已恢复工作包')
      })
    }
}
async function download(what) {
  await task('正在准备文件…', async () => {
    const r = await fetchOK('/' + what + '.zip')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(await r.blob())
    a.download = 'EnvFigure-' + (what === 'public' ? 'gallery' : 'work') + '.zip'
    document.body.append(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(a.href), 60000)
    toast('已生成 ' + a.download + '，请在下载列表查看')
  })
}
function exportDialog() {
  const n = count('approved')
  const links =
    db.links.length +
    docs().filter((p) => p.link_only && !p.index_public).length +
    new Set(
      rows()
        .filter(
          (f) => f.status === 'link' && !db.papers[f.doi].index_public && !db.papers[f.doi].link_only,
        )
        .map((f) => f.doi),
    ).size
  modal(
    '导出公开图库',
    `<div class="form"><h3>公开索引 ${indexed()} 篇　·　配图 ${n} 张　·　仅链接 ${links} 条</h3>
 <p>首页每篇只展示一张代表图，点开后可浏览本篇其余已审核图片。解压后打开 index.html 查看，不会更新线上网站。</p>
 <div class="hint">公开索引只包含勾选论文的题名、作者、年份、期刊、DOI 与主题。待审核和已撤回图片、原图注及内部审核记录均不导出。</div>
 ${n ? '' : '<p class="small">暂无通过审核的图片。可先导出公开索引和文献链接。</p>'}
 <div class="formfoot"><button data-tab="review" data-stage-start="1">前往审核</button><button class="solid" data-do="public" ${n + links + indexed() ? '' : 'disabled'}>${icon('download')}下载 ZIP</button></div></div>`,
  )
}
document.addEventListener('submit', (e) => {
  e.preventDefault()
  const form = e.target
  const fields = new FormData(form)
  const data = Object.fromEntries(fields)
  if (form.id === 'searchForm')
    task('正在检索 Crossref…', async () => {
      query = data.query
      journal = data.journal
      yearFrom = data.year_from
      yearTo = data.year_to
      limit = data.limit
      results = (await post('/search', data)).rows
      render()
    })
  if (form.id === 'reviewForm')
    task('正在保存审核…', async () => {
      data.id = reviewID
      data.topics = fields.getAll('topics')
      data.cover = data.cover === 'on'
      data.verified = data.verified === 'on'
      const advance = e.submitter?.dataset.next === 'true'
      const ids = advance ? filtered().map((f) => f.id) : []
      const pos = ids.indexOf(reviewID)
      await post('/review', data)
      closeDlg()
      render()
      if (advance && pos !== -1) {
        const remaining = filtered().map((f) => f.id)
        const next = [...ids.slice(pos + 1), ...ids.slice(0, pos)].find((id) => remaining.includes(id))
        if (next) {
          cardPage = Math.floor(remaining.indexOf(next) / pageSize) + 1
          cards()
          review(next)
        }
      }
      toast('本次会话已保存 · ' + statusLabels[data.status])
    })
  if (form.id === 'uploadForm')
    task('正在提取、压缩与去重…', async () => {
      const { doi, file, label, page } = data
      const isPdf = !data.replace && /\.pdf$/i.test(file.name)
      const path =
        (isPdf ? '/pdf' : '/picture') +
        '?' +
        new URLSearchParams({ doi, label, page, replace: data.replace || '' })
      const answer = await post(path, file)
      if (answer.replaced) {
        closeDlg()
        render()
        review(answer.replaced)
        toast('校正成功，请重新核实图片授权。')
      } else showImport(answer, doi)
    })
})
function zoom() {
  const preview = $('#reviewPreview')
  if (!preview || !reviewID) return
  const d = document.createElement('dialog')
  d.className = 'large-preview'
  d.innerHTML = `<div class="dialoghead"><h2>${esc(db.figures[reviewID].label)}</h2><div class="row"><button type="button" aria-pressed="false">实际像素</button>${iconBtn('close', '关闭大图', 'data-do="unzoom"')}</div></div>
  <div class="zoom-viewport" tabindex="0" aria-label="图片预览，可切换到实际像素后滚动查看"></div>`
  const viewport = d.querySelector('.zoom-viewport')
  const button = d.querySelector('[aria-pressed]')
  function toggleSize() {
    const actual = viewport.classList.toggle('actual')
    button.setAttribute('aria-pressed', String(actual))
    button.textContent = actual ? '适合窗口' : '实际像素'
  }
  // 复用已载入的预览图，避免放大时再次请求大文件。
  const placeholder = document.createElement('div')
  placeholder.style.height = preview.offsetHeight + 'px'
  preview.replaceWith(placeholder)
  delete preview.dataset.do
  viewport.append(preview)
  button.onclick = preview.onclick = toggleSize
  d.onclose = () => {
    preview.onclick = null
    preview.dataset.do = 'zoom'
    placeholder.replaceWith(preview)
    d.remove()
  }
  document.body.append(d)
  d.showModal()
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('button,[data-do]')
  if (!b || !db) return
  const d = b.dataset,
    act = d.do
  if (act === 'stopBatch' && queue) {
    queue.stop = true
    b.disabled = true
    b.textContent = '正在完成本篇…'
    return
  }
  if (working) return
  if (d.cardpage) return changePage('cardpage', Number(d.cardpage))
  if (d.paperpage) return changePage('paperpage', Number(d.paperpage))
  if (act === 'autoSelected') return runQueue()
  if (act === 'priority') {
    filters.priority = !filters.priority
    cardPage = 1
    return render()
  }
  if (act === 'unmark' || act === 'clearPaperFilters') {
    selected.clear()
    if (act === 'unmark') return collection()
    paperPage = 1
    paperFilters = {}
    return render()
  }
  if (d.tab) {
    if (!canLeaveReview()) return
    if (dlg.open) closeDlg()
    if (d.stageStart) stage = 'pending'
    return go(d.tab)
  }
  if (d.view) {
    mode = d.view
    return cards()
  }
  if (d.stage) {
    stage = d.stage
    filters = {}
    cardPage = 1
    return render()
  }
  if (d.review) return review(d.review)
  if (act === 'clearTopics') {
    b.form.querySelectorAll('input[name="topics"]').forEach((input) => (input.checked = false))
    return
  }
  if (d.step) {
    const seq = series(reviewID),
      i = seq.findIndex((f) => f.id === reviewID)
    return review(seq[(i + Number(d.step) + seq.length) % seq.length].id)
  }
  if (d.find) {
    cardPage = 1
    filters = { q: d.find }
    go('library', false)
    window.scrollTo(0, 0)
    return
  }
  if (d.paperlink)
    return task('正在更新文献…', async () => {
      const enabled = !db.papers[d.paperlink].link_only
      await post('/link', { doi: d.paperlink, enabled })
      selected.delete(d.paperlink)
      render()
      toast(
        enabled
          ? db.papers[d.paperlink].index_public
            ? '已设为仅链接，保留公开索引条目'
            : '导出时只列出题名和 DOI'
          : '已取消仅链接',
      )
    })
  if (d.upload) return uploaded(d.upload)
  if (d.collect || act === 'collectAll')
    return task('核对并导入文献…', async () => {
      const ids = d.collect ? [d.collect] : results.filter((p) => !db.papers[p.doi]).map((p) => p.doi)
      const r = await post('/collect', { ids })
      render()
      toast('已收录 ' + r.added + ' 篇新文献')
    })
  if (d.auto)
    return task('正在核验许可并获取配图，可能需要一两分钟…', async () => {
      const r = await post('/auto', { doi: d.auto })
      showImport(r, d.auto)
    })
  switch (act) {
    case 'export':
      return exportDialog()
    case 'public':
      closeDlg()
      return download('public')
    case 'backup':
      return download('private')
    case 'restore':
      return $('#restoreInput').click()
    case 'merge':
      if (!db.cloud) $('#mergeInput').click()
      return
    case 'clearResults':
      results = undefined
      return render()
    case 'correct':
      if (!canLeaveReview()) return
      return uploaded(db.figures[reviewID].doi, reviewID)
    case 'zoom':
      return zoom()
    case 'unzoom':
      return b.closest('dialog').close()
    case 'close':
      if (!canLeaveReview()) return
      return closeDlg()
    case 'reset':
      filters = {}
      cardPage = 1
      return render()
    case 'cloud':
      if (confirm('将当前文献、图片、审核记录和备注保存至已配置的 Supabase 私有项目？'))
        task('正在保存到云端…', async () => {
          await post('/save')
          render()
          toast('云端保存成功')
        })
      break
    case 'exit':
      if (confirm((db.dirty ? '未导出或未保存到云端的更改将丢失。' : '') + '确定停止管理台服务？'))
        task('正在退出…', async () => {
          await post('/shutdown')
          exited = true
          $('header').hidden = true
          root.innerHTML = empty('管理台已关闭', '可以关闭此页面。需要使用时，请在仓库根目录重新运行 python -m backend.app --temporary --open。')
        })
      break
  }
})
async function initialize() {
  try {
    db = await (await fetchOK('/state')).json()
    render()
  } catch {
    root.innerHTML = empty('无法读取管理台', '请重新打开启动管理台并刷新页面。')
  }
}
initialize()
window.addEventListener('beforeunload', (e) => {
  const form = $('#reviewForm')
  if (!exited && (queue || (form && reviewSnapshot(form) !== initialReview))) {
    e.preventDefault()
    e.returnValue = true
  }
})
setInterval(async () => {
  if (!exited) {
    try {
      await fetchOK('/ping')
    } catch {
      toast('管理服务已停止或会话已过期，请重新打开管理台。', true)
    }
  }
}, 60000)
