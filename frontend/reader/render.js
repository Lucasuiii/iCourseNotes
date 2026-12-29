/**
 * Markdown + KaTeX rendering pipeline.
 * Sets window.ICS.render global.
 *
 * Depends on CDN globals: marked, DOMPurify, renderMathInElement
 *
 * Pipeline: stash formulas → marked → restore formulas → DOMPurify → KaTeX
 * We stash formula delimiters before marked.parse() because characters like
 * * and _ inside $...$ LaTeX (e.g. D^*, P_n, \sum_{i=1}) would otherwise
 * be treated as markdown emphasis and break the formula structure.
 */

window.ICS = window.ICS || {};

function _escapeHtmlText(text) {
  return String(text).replace(/[&<>"']/g, ch => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function _sanitizeHighlight(html, plainText) {
  if (!window.DOMPurify) return _escapeHtmlText(plainText);
  return DOMPurify.sanitize(html, { ALLOWED_TAGS: ["mark"], ALLOWED_ATTR: [] });
}

/** Leave Markdown code intact and protect formulas from emphasis parsing. */
function _stashFormulas(mdText) {
  const formulas = [];
  let prefix = '\uE000', serial = 0;
  while (mdText.includes(prefix)) prefix = '\uE000' + (++serial) + ':';
  // Match opening fences/spans alongside TeX so a completed code token
  // is skipped before its dollar signs can pair with a later formula.
  const tokens = /^ {0,3}(?:`{3,}|~{3,})|`+|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]|\$\$([\s\S]*?)\$\$|\$([^$]+?)\$/gm;
  let tokenizer, cursor = 0, text = '', match;
  while ((match = tokens.exec(mdText))) {
    if (/^[ `~]/.test(match[0])) {
      tokenizer ||= new marked.Lexer().tokenizer;
      const rest = mdText.slice(match.index);
      const block = match.index === 0 || mdText[match.index - 1] === '\n';
      const code = (block && tokenizer.fences(rest)) || tokenizer.codespan(rest);
      if (code) tokens.lastIndex = match.index + code.raw.length;
      continue;
    }
    text += mdText.slice(cursor, match.index) + prefix + formulas.length + '\uE001';
    formulas.push(match[1] !== undefined ? '\\[' + match[1] + '\\]' :
                  match[2] !== undefined ? '\\(' + match[2] + '\\)' : match[0]);
    cursor = tokens.lastIndex;
  }
  return { text: text + mdText.slice(cursor), formulas, prefix };
}

/** Replace once, without rescanning the whole document for each formula. */
function _restoreFormulas(html, formulas, prefix) {
  if (!formulas.length) return html;
  return html.replace(new RegExp(prefix + '(\\d+)\uE001', 'g'),
    (raw, index) => index < formulas.length ? _escapeHtmlText(formulas[index]) : raw);
}

var _figureBlobUrls = new Map();
var _figureBoundElements = new WeakSet();
var _figureDialog = null;
const _originalFiguresKey = 'ics.reader.originalFigures';
try {
  document.documentElement.toggleAttribute('data-original-figures', localStorage.getItem(_originalFiguresKey) === '1');
} catch (_) { /* Storage may be unavailable in an embedded reader. */ }

// Sample only decoded classroom JPEGs. A small bright label on a dark slide
// should not dim the whole image. CSS handles theme changes without resampling.
function _classifyFigure(img) {
  if (!img.naturalWidth) return;
  try {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 16;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(img, 0, 0, 16, 16);
    const pixels = ctx.getImageData(0, 0, 16, 16).data;
    let bright = 0;
    for (let i = 0; i < pixels.length; i += 4) {
      if (.2126 * pixels[i] + .7152 * pixels[i + 1] + .0722 * pixels[i + 2] >= 200) bright++;
    }
    img.classList.toggle('ics-bright-figure', bright >= 128);
  } catch (_) { /* Keep original brightness if canvas readback is blocked. */ }
}

function _figureDimmingControl() {
  const root = document.documentElement;
  const label = document.createElement('label');
  label.className = 'summary-figure-dimming';
  const input = document.createElement('input');
  input.type = 'checkbox';
  input.checked = !root.hasAttribute('data-original-figures');
  input.addEventListener('change', () => {
    root.toggleAttribute('data-original-figures', !input.checked);
    try { localStorage.setItem(_originalFiguresKey, input.checked ? '0' : '1'); }
    catch (_) { /* The current reader still honors the preference. */ }
  });
  label.append(input, '夜间图片降亮');
  return label;
}

function _bindFigurePreview(element) {
  for (const img of element.querySelectorAll('[data-classroom-preview] > img.summary-classroom-figure')) {
    if (!img.src.startsWith('blob:')) continue;
    if (img.complete) _classifyFigure(img);
    else img.addEventListener('load', () => _classifyFigure(img), { once: true });
  }
  if (_figureBoundElements.has(element)) return;
  _figureBoundElements.add(element);
  element.addEventListener('click', function (event) {
    var button = event.target.closest('[data-classroom-preview]');
    if (!button || !element.contains(button)) return;
    var source = button.querySelector('img');
    if (!source || !Array.from(_figureBlobUrls.values()).includes(source.getAttribute('src'))) return;
    if (_figureDialog) { _figureDialog.close(); _figureDialog.remove(); }
    var dialog = document.createElement('dialog'); dialog.className = 'summary-figure-modal';
    var close = document.createElement('button'); close.type = 'button'; close.textContent = '关闭';
    close.className = 'summary-figure-close'; close.addEventListener('click', () => dialog.close());
    var image = document.createElement('img'); image.src = source.src; image.alt = source.alt;
    if (source.classList.contains('ics-bright-figure')) image.classList.add('ics-bright-figure');
    dialog.append(close, _figureDimmingControl(), image); document.body.appendChild(dialog); _figureDialog = dialog;
    dialog.addEventListener('close', function () { dialog.remove(); if (_figureDialog === dialog) _figureDialog = null; button.focus(); });
    dialog.addEventListener('click', function (e) { if (e.target === dialog) dialog.close(); });
    dialog.showModal();
  });
}
function _releaseFigureUrls(keep) {
  for (var [id, url] of _figureBlobUrls) {
    if (!keep.has(id)) {
      if (_figureDialog && _figureDialog.querySelector('img').getAttribute('src') === url) _figureDialog.close();
      URL.revokeObjectURL(url); _figureBlobUrls.delete(id);
    }
  }
}

function _renderMarkdown(mdText, figures, options) {
  if (!mdText) return "";
  var stashed = _stashFormulas(mdText);
  var rawHtml = marked.parse(stashed.text, { breaks: true });
  var restored = _restoreFormulas(rawHtml, stashed.formulas, stashed.prefix);
  var html = DOMPurify.sanitize(restored, { USE_PROFILES: { html: true } });
  var wrapper = document.createElement('div'); wrapper.innerHTML = html;
  var accepted = new Map();
  if (Array.isArray(figures)) {
    for (var figure of figures) {
      if (figure && /^[0-9a-f]{64}$/.test(figure.id) && figure.mime === 'image/jpeg' &&
          typeof figure.data === 'string' && figure.data.length <= 1048576 &&
          /^[A-Za-z0-9+/]+=*$/.test(figure.data)) accepted.set(figure.id, figure);
    }
  }
  var active = new Set();
  for (var img of wrapper.querySelectorAll('img')) {
    var match = /^#icourse-figure-([0-9a-f]{64})$/.exec(img.getAttribute('src') || '');
    if (options?.exportImages && !match) { img.remove(); continue; }
    if (!match) continue;
    var id = match[1], image = accepted.get(id);
    if (!image) { img.replaceWith(document.createTextNode('（课堂配图不可用）')); continue; }
    try {
      if (options?.exportImages) {
        var decoded = atob(image.data);
        if (decoded.charCodeAt(0) !== 255 || decoded.charCodeAt(1) !== 216) throw new Error('Invalid JPEG');
        img.src = 'data:image/jpeg;base64,' + image.data;
        img.loading = 'eager'; img.className = 'summary-classroom-figure';
        continue;
      }
      var url = _figureBlobUrls.get(id);
      if (!url) {
        var raw = atob(image.data), bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
        if (bytes[0] !== 255 || bytes[1] !== 216) throw new Error('Invalid JPEG');
        url = URL.createObjectURL(new Blob([bytes], {type: 'image/jpeg'}));
        _figureBlobUrls.set(id, url);
      }
      active.add(id); img.src = url; img.setAttribute('loading', 'lazy'); img.setAttribute('decoding', 'async');
      img.className = 'summary-classroom-figure';
      var link = document.createElement('button');
      link.type = 'button'; link.className = 'summary-figure-button'; link.setAttribute('data-classroom-preview', '');
      link.setAttribute('aria-label', '查看大图：' + img.alt); link.title = '查看课堂原图';
      img.replaceWith(link); link.appendChild(img);
    } catch (e) { img.replaceWith(document.createTextNode('（课堂配图不可用）')); }
  }
  if (Array.isArray(figures) && !options?.exportImages) _releaseFigureUrls(active);
  return wrapper.innerHTML;
}

function _activateKaTeX(element) {
  _bindFigurePreview(element);
  if (typeof renderMathInElement !== "function") return;
  renderMathInElement(element, {
    delimiters: [
      { left: "$$", right: "$$", display: true },
      { left: "\\[", right: "\\]", display: true },
      { left: "\\(", right: "\\)", display: false },
      // NOTE: $...$ intentionally omitted from KaTeX — converted to \(...\) in _stashFormulas
    ],
    throwOnError: false,
  });
}

const _annotationMath = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$([^$\n]+?)\$/g;

// Keep TeX commands intact while escaping prose for the Markdown/PDF pipeline.
function _annotationMarkdown(text, escape) {
  const source = String(text || '');
  let result = '', cursor = 0;
  for (const match of source.matchAll(_annotationMath)) {
    result += escape(source.slice(cursor, match.index));
    result += match[0].replace(/[<>]/g, x => x === '<' ? '\\lt ' : '\\gt ').replace(/\r?\n/g,' ');
    cursor = match.index + match[0].length;
  }
  return result + escape(source.slice(cursor));
}

// Work with text nodes only. Search excerpts are untrusted, never Markdown/HTML.
function _mathPreview(element, text, query = '', full = false) {
  element.replaceChildren();
  const source = String(text || '');
  const index = query ? source.toLowerCase().indexOf(query.toLowerCase()) : -1;
  const start = Math.max(0, index - 45);
  const end = full ? source.length : Math.min(source.length, start + 150 + query.length);
  const appendText = (from, to) => {
    const a = Math.max(from, start), b = Math.min(to, end);
    if (a >= b) return;
    if (index >= a && index + query.length <= b) {
      const mark = document.createElement('mark');
      mark.textContent = source.slice(index, index + query.length);
      element.append(source.slice(a,index), mark, source.slice(index + query.length,b));
    } else element.append(source.slice(a,b));
  };
  let cursor = 0;
  for (const match of source.matchAll(_annotationMath)) {
    if (match.index >= end) break;
    appendText(cursor, match.index);
    cursor = match.index + match[0].length;
    if (cursor <= start || match.index >= end) continue;
    const tex = match.slice(1).find(x => x !== undefined);
    const node = document.createElement('span');
    try {
      if (!window.katex || tex.length > 8000) throw Error();
      const displayMode = full && (match[1] !== undefined || match[2] !== undefined);
      window.katex.render(tex, node, {displayMode, trust:false, maxExpand:200, maxSize:5});
    } catch { node.textContent = match[0]; }
    element.append(node);
  }
  appendText(cursor,source.length);
}

function _plainSnippet(mdText, maxLen) {
  maxLen = maxLen || 100;
  if (!mdText) return "";
  var text = mdText
    .replace(/\$\$.+?\$\$/gs, "...")
    .replace(/\\\[.+?\\\]/gs, "...")
    .replace(/\$[^$]+?\$/g, "...")
    .replace(/\\\(.+?\\\)/g, "...")
    .replace(/#{1,6}\s+/g, "")
    .replace(/\*{1,3}(.+?)\*{1,3}/g, "$1")
    .replace(/`{1,3}[^`]*`{1,3}/g, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[|:\-]+/g, " ")
    .replace(/\n+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return text.length > maxLen ? text.slice(0, maxLen) + "..." : text;
}

window.ICS.render = {
  clearFigures() { _releaseFigureUrls(new Set()); },
  renderMarkdown: _renderMarkdown,
  mathPreview: _mathPreview,
  annotationMarkdown: _annotationMarkdown,
  annotationText(element, text) { _mathPreview(element, text, '', true); },
  activateKaTeX: _activateKaTeX,
  plainSnippet: _plainSnippet,
  escapeHtmlText: _escapeHtmlText,
  sanitizeHighlight: _sanitizeHighlight,
};
