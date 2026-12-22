'use strict';

// Minimal DOM: enough to build the overlay, press its buttons and catch downloads.

class Element {
  constructor(tag, page) {
    this.tagName = tag.toUpperCase();
    this.page = page;
    this.children = [];
    this.dataset = {};
    this.style = {};
    this.value = '';
    this.textContent = '';
  }
  append(...kids) { this.children.push(...kids); }
  appendChild(kid) { this.children.push(kid); return kid; }
  remove() {}
  click() {
    if (this.tagName === 'A') {
      this.page.downloads.push({ name: this.download, data: JSON.parse(this.page.blobs.get(this.href)) });
      return undefined;
    }
    return this.disabled ? undefined : this.onclick();
  }
  *walk() {
    for (const c of this.children) {
      if (!(c instanceof Element)) continue;
      yield c;
      yield* c.walk();
    }
  }
  querySelectorAll(selector) {
    if (selector !== 'button[data-run]') throw new Error(`unsupported selector ${selector}`);
    return [...this.walk()].filter((e) => e.tagName === 'BUTTON' && e.dataset.run);
  }
}

function fakeDom() {
  const page = { downloads: [], blobs: new Map() };
  const body = new Element('body', page);
  page.document = { body, createElement: (tag) => new Element(tag, page) };
  page.URL = {
    createObjectURL: (blob) => { const url = `blob:${page.blobs.size}`; page.blobs.set(url, blob.text); return url; },
    revokeObjectURL: () => {},
  };
  page.Blob = class { constructor(parts) { this.text = parts.join(''); } };
  const find = (what, test) => {
    const hit = [...body.walk()].find(test);
    if (!hit) throw new Error(`no element: ${what}`);
    return hit;
  };
  page.button = (label) => find(label, (e) => e.tagName === 'BUTTON' && e.textContent === label);
  page.input = (placeholder) => find(placeholder, (e) => e.placeholder === placeholder);
  page.textarea = () => find('log', (e) => e.tagName === 'TEXTAREA');
  page.fileInputs = () => [...body.walk()].filter((e) => e.type === 'file');
  page.texts = () => [...body.walk()].map((e) => e.textContent);
  return page;
}

module.exports = { fakeDom };
