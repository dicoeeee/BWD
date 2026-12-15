import { expect, type Page } from "@playwright/test";

export async function controls(page: Page) {
  const errors = await page.evaluate(() => {
    const issues: string[] = [];
    const visible = (e: Element) => e.getClientRects().length > 0;
    const name = (e: Element) => e.getAttribute("aria-label") || e.textContent?.trim().slice(0, 45) || e.tagName;
    const inside = (outer: DOMRect, inner: DOMRect) =>
      inner.left >= outer.left - 1 && inner.right <= outer.right + 1 &&
      inner.top >= outer.top - 1 && inner.bottom <= outer.bottom + 1;
    const box = (e: Element) => e.getBoundingClientRect();
    for (const group of document.querySelectorAll("main form, header, header .versions, header .versions a")) {
      if (!visible(group)) continue;
      const children = [...group.children].filter(visible);
      for (const [index, el] of children.entries()) {
        const rect = box(el);
        if (!inside(box(group), rect)) issues.push(name(el) + " outside container");
        for (const previous of children.slice(0, index)) {
          const other = box(previous);
          if (Math.min(rect.right, other.right) > Math.max(rect.left, other.left) + 1 &&
              Math.min(rect.bottom, other.bottom) > Math.max(rect.top, other.top) + 1)
            issues.push(name(el) + " overlaps " + name(previous));
        }
      }
    }
    for (const el of document.querySelectorAll("main form button, header button, .versions a, .versions > span")) {
      if (!visible(el)) continue;
      const rect = box(el);
      if (el.matches(".versions a, .versions > span") && rect.height > 32)
        issues.push(name(el) + " exceeds one line " + rect.height);
      if (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)
        issues.push(name(el) + " overflow " + el.scrollWidth + "/" + el.clientWidth);
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (!node.textContent?.trim()) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        const text = range.getBoundingClientRect();
        const parent = node.parentElement!;
        const css = getComputedStyle(parent);
        if (css.textOverflow === "ellipsis" && css.overflowX === "hidden" && el.getAttribute("title")?.includes(node.textContent.trim())) {
          if (!inside(rect, box(parent)) || parent.clientWidth < 32) issues.push(name(el) + " missing visible label");
        } else if (!inside(rect, text)) issues.push(name(el) + " text escapes box");
      }
      // Hit-test unobscured controls only when they are in the viewport and no modal is open.
      if (rect.top >= (el.closest("header") ? 0 : 48) && rect.bottom <= innerHeight && !document.querySelector("dialog[open]")) {
        for (const x of [rect.left + 5, rect.right - 5]) {
          const top = document.elementFromPoint(x, rect.top + rect.height / 2);
          if (!el.contains(top)) issues.push(name(el) + " covered by " + top?.tagName);
        }
      }
    }
    return issues;
  });
  console.log(`control bounds · violations=${errors.length}`);
  expect(errors, "control bounds, text clipping and overlap").toEqual([]);
}
