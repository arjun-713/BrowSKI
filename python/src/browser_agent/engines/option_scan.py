"""Read and set the choices of a product or configuration page inside the page.

Stores hide the real radio button and print prices, footnotes and "or" beside it, so an
agent that works from clickable labels clicks the wrong thing. This script reads the
controls themselves. It returns text and states only and changes nothing unless asked.
"""

from __future__ import annotations

import json
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field

from browser_agent.engines.agent_pointer import show_pointer

_SCAN = r"""(command) => {
  const CURRENCY = '(?:[$€£₹¥₩₽₺₫฿₪₱]|\\b(?:USD|EUR|INR|GBP|CHF|CAD|AUD|SEK|NOK|DKK|PLN)\\b|' +
    '\\bRs\\.?|\\bkr\\b|zł)';
  const PRICE = new RegExp(CURRENCY + '\\s*\\d|\\d\\s*' + CURRENCY, 'i');
  // A label often reads "16GB From $20/mo. or $200": the option is only the part before.
  const PRICE_TAIL = new RegExp('\\s*(?:\\b(?:from|only|or|for)\\s*)?[+−–-]?\\s*(?:' + CURRENCY +
    '\\s*\\d|\\d[\\d.,]*\\s*' + CURRENCY + ').*$', 'i');
  const clean = text => (text || '').replace(/\s+/g, ' ').trim();
  const roots = [document];
  for (let i = 0; i < roots.length && roots.length < 400; i++)
    for (const element of roots[i].querySelectorAll('*'))
      if (element.shadowRoot) roots.push(element.shadowRoot);
  const all = selector => roots.flatMap(root => [...root.querySelectorAll(selector)]);
  const boxed = element => !!element && getComputedStyle(element).visibility !== 'hidden' &&
    [...element.getClientRects()].some(box => box.width > 1 && box.height > 1);
  const byIds = (element, name) => clean((element.getAttribute(name) || '').split(/\s+/)
    .map(id => id && element.getRootNode().getElementById?.(id)?.textContent || '').join(' '));
  // innerText runs words together in collapsed sections, so join the text nodes there.
  const textOf = element => {
    if (element.getClientRects().length) return element.innerText || element.textContent || '';
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    const parts = [];
    while (walker.nextNode()) parts.push(clean(walker.currentNode.data));
    return parts.filter(Boolean).join('\n');
  };
  const pathOf = element => {
    const steps = [];
    for (let node = element; node && node !== document.body; node = node.parentElement)
      steps.push(`${node.tagName}${node.parentElement ?
        [...node.parentElement.children].indexOf(node) : ''}`);
    return steps.join('<');
  };
  const inPageFrame = element => !!element.closest('nav,footer,[role=navigation],[role=tablist]');

  const wrappers = control => control.labels?.length ? [...control.labels]
    : [control.closest('label')].filter(Boolean);
  const caption = control => {
    const own = wrappers(control);
    const texts = own.map(textOf);
    if (!clean(texts.join(' ')) && !control.matches('input')) texts.push(textOf(control));
    const text = texts.join('\n');
    const image = [control, ...own].map(e => e.querySelector?.('img[alt]')?.alt).find(Boolean);
    const spare = control.getAttribute('aria-label') || byIds(control, 'aria-labelledby') ||
      image || control.title || (control.matches('input') ? control.value : '');
    const badge = /^(new|popular|recommended|best ?seller|sale|only|limited)$/i;
    const all = text.split('\n').map(clean).filter(line => line && !/^footnote/i.test(line));
    const lines = all.filter((line, index) => index === all.length - 1 || !badge.test(line));
    return lines.length ? {name: lines[0].replace(PRICE_TAIL, '') || lines[0], text: clean(text)}
      : {name: clean(spare), text: clean(spare)};
  };
  const isChosen = control => control.matches('input[type=radio],input[type=checkbox]')
    ? control.checked
    : ['aria-checked', 'aria-pressed', 'aria-selected']
        .some(name => control.getAttribute(name) === 'true') ||
      /(^|[\s_-])(is-)?(selected|active|checked|current)($|[\s_])/i.test(control.className || '');

  const heading = (control, members) => {
    const inOption = element => members.some(member =>
      member.contains(element) || wrappers(member).some(label => label.contains(element)));
    let node = control;
    for (let level = 0; level < 10 && node; level++) {
      const parent = node.parentElement || node.getRootNode().host;
      if (!parent || parent === document.body) break;
      const before = [...parent.querySelectorAll('h1,h2,h3,h4,h5,h6,legend,[role=heading]')]
        .filter(e => control.compareDocumentPosition(e) & 2 && !inOption(e) &&
          clean(e.textContent));
      if (before.length) return clean(before[before.length - 1].textContent);
      node = parent;
    }
    return '';
  };
  const titleOf = (members, box) => {
    const legend = members[0].closest('fieldset')?.querySelector('legend');
    return (clean(legend?.innerText || legend?.textContent) ||
      (box && (clean(box.getAttribute('aria-label')) || byIds(box, 'aria-labelledby'))) ||
      heading(members[0], members) || clean((members[0].name || '').replace(/[_-]+/g, ' ')) ||
      'Options').slice(0, 120);
  };

  const groups = new Map();
  const add = (key, kind, control, box) => {
    if (!groups.has(key)) groups.set(key, {kind, members: [], box});
    groups.get(key).members.push(control);
  };
  const sharedBox = (control, selector) => {
    let node = control.parentElement;
    for (let level = 0; level < 5 && node; level++, node = node.parentElement)
      if (node.querySelectorAll(selector).length > 1) return node;
    return null;
  };
  const forms = new Map();
  const formId = control => {
    if (!forms.has(control.form)) forms.set(control.form, forms.size);
    return forms.get(control.form);
  };
  for (const control of all('input[type=radio]'))
    add(control.name ? `r:${formId(control)}:${control.name}` : control.closest('fieldset') ||
      control.parentElement, 'one', control, control.closest('[role=radiogroup],[role=group]'));
  for (const control of all('input[type=checkbox]')) {
    const box = control.closest('fieldset,[role=group]') ||
      sharedBox(control, 'input[type=checkbox]');
    add(box || control, 'many', control, box);
  }
  for (const control of all('[role=radio]:not(input[type=radio])')) {
    const box = control.closest('[role=radiogroup]') || sharedBox(control, '[role=radio]');
    if (box) add(box, 'one', control, box);
  }
  for (const control of all('[aria-pressed]')) {
    const box = sharedBox(control, '[aria-pressed]');
    if (box && !inPageFrame(control)) add(box, 'one', control, box);
  }
  for (const control of all('select')) add(control, 'list', control, null);
  // Swatches without any semantics: siblings of which exactly one is marked by its class.
  for (const control of all('button,a,li,div,span')) {
    if (!/(^|[\s_-])(is-)?(selected|active|checked)($|[\s_])/i.test(control.className?.baseVal ??
      control.className ?? '')) continue;
    const box = control.parentElement;
    if (!box || groups.has(box) || inPageFrame(control)) continue;
    const siblings = [...box.children].filter(e => e.tagName === control.tagName);
    const plain = siblings.every(e => clean(caption(e).text).length < 80 &&
      !e.querySelector('input,select,[role=radio],[aria-pressed]') &&
      !e.matches('[aria-pressed],[role]'));
    if (plain && siblings.length > 1 && siblings.length < 40 &&
        siblings.filter(isChosen).length === 1)
      for (const sibling of siblings) add(box, 'one', sibling, box);
  }

  const found = [];
  for (const {kind, members, box} of groups.values()) {
    if (kind === 'list') {
      const list = members[0];
      const own = wrappers(list).map(e => clean(e.textContent)).join(' ');
      found.push({kind, controls: [list], native: true, shown: boxed(list),
        title: (clean(list.getAttribute('aria-label')) || own || titleOf([list], null))
          .slice(0, 120),
        options: [...list.options].map(option => ({name: clean(option.text),
          text: clean(option.text), chosen: option.selected, disabled: option.disabled ||
          list.disabled || (option.value === '' && !option.selected)}))});
      continue;
    }
    const shown = members.map(e => boxed(e) || wrappers(e).some(boxed));
    found.push({kind, controls: members, native: members[0].matches('input,[role=radio]'),
      shown: shown.some(Boolean), title: titleOf(members, box),
      options: members.map((control, index) => ({...caption(control), chosen: isChosen(control),
        disabled: control.disabled || control.getAttribute('aria-disabled') === 'true' ||
          (shown.some(Boolean) && !shown[index])}))});
  }
  const usable = found.filter(group => group.native
    ? group.options.some(option => option.name) : group.options.every(option => option.name));
  usable.sort((a, b) => a.controls[0].compareDocumentPosition(b.controls[0]) & 4 ? -1 : 1);

  let acted = null;
  if (command.group !== undefined) {
    const group = usable[command.group];
    const option = group?.options[command.option];
    if (!option || option.name !== command.name) return JSON.stringify({acted: 'changed'});
    const control = group.kind === 'list' ? group.controls[0] : group.controls[command.option];
    const target = boxed(control) ? control : wrappers(control).find(boxed) || control;
    target.scrollIntoView({block: 'center'});
    if (command.locate) {
      const area = target.getBoundingClientRect();
      if (area.width && area.height)
        acted = {x: area.x, y: area.y, width: area.width, height: area.height};
    } else if (group.kind === 'list') {
      control.selectedIndex = command.option;
      for (const type of ['input', 'change'])
        control.dispatchEvent(new Event(type, {bubbles: true}));
      acted = 'done';
    } else if (command.mouse) {
      const area = target.getBoundingClientRect();
      const point = {x: area.x + area.width / 2, y: area.y + area.height / 2};
      const hit = target.getRootNode().elementFromPoint?.(point.x, point.y);
      const nested = hit?.closest?.('a,button');
      const free = hit && target.contains(hit) && (!nested || nested.contains(target));
      acted = free ? point : 'covered';
    } else {
      control.click();
      acted = 'done';
    }
  }

  const optionTexts = new Set(usable.flatMap(group =>
    group.kind === 'list' ? [] : group.controls.flatMap(e => [e, ...wrappers(e)])));
  const inOption = element => {
    for (let node = element; node; node = node.parentElement)
      if (optionTexts.has(node)) return true;
    return false;
  };
  const prices = [];
  for (const element of all('span,div,p,strong,b,em,ins,td,dd,output,data,h1,h2,h3,h4,h5,h6')) {
    const text = clean(element.textContent);
    if (text.length > 70 || !PRICE.test(text) || prices.length >= 80) continue;
    if ([...element.children].some(child => PRICE.test(clean(child.textContent)))) continue;
    if (element.closest('s,del,strike,nav,footer,script,style') || !boxed(element)) continue;
    if (inOption(element)) continue;
    // The words around a price say what it is for, unless they are half the page.
    let context = text;
    for (let node = element; node && context.length < text.length + 6; node = node.parentElement) {
      const wider = clean(node.innerText);
      if (wider.length > 200) break;
      context = wider || context;
    }
    prices.push({text, context, place: pathOf(element)});
  }
  return JSON.stringify({acted, url: location.href, title: document.title, prices,
    groups: usable.map(({controls, ...group}) => ({...group, tag: controls[0].tagName}))});
}"""


class ScannedOption(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")
    name: str
    text: str
    chosen: bool = False
    disabled: bool = False


class OptionGroup(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")
    # one: radio-like; many: checkboxes; list: a select element.
    kind: str
    title: str
    options: list[ScannedOption]
    shown: bool = True
    native: bool = True
    tag: str = ""


class PagePrice(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")
    text: str
    context: str
    # Position in the document, the same before and after a choice.
    place: str = ""


class OptionPage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")
    url: str
    title: str
    groups: list[OptionGroup] = Field(default_factory=list[OptionGroup])
    prices: list[PagePrice] = Field(default_factory=list[PagePrice])


async def _run(browser: Any, command: dict[str, object]) -> dict[str, Any]:
    page = await browser.get_current_page()
    if page is None:
        raise RuntimeError("The task has no open page.")
    result = await browser.cdp_client.send.Runtime.evaluate(
        params={"expression": f"({_SCAN})({json.dumps(command)})", "returnByValue": True},
        session_id=await page.session_id,
    )
    if "exceptionDetails" in result:
        raise RuntimeError("The options of this page could not be read.")
    return json.loads(result["result"]["value"])


async def scan_options(browser: Any) -> OptionPage:
    return OptionPage.model_validate(await _run(browser, {}))


async def press_option(
    browser: Any, group: int, option: int, name: str, *, mouse: bool = False
) -> bool:
    """Set one scanned option; False when the page changed or it cannot be reached."""
    command: dict[str, object] = {"group": group, "option": option, "name": name}
    page = await browser.get_current_page()
    if page is None:
        raise RuntimeError("The task has no open page.")
    session_id = await page.session_id
    if not mouse:
        # The page's own controls are set directly, so show where that happens.
        place = (await _run(browser, {**command, "locate": True}))["acted"]
        if isinstance(place, dict):
            box = cast(dict[str, float], place)
            await show_pointer(browser, session_id, box=box, press=True)
    acted = (await _run(browser, {**command, "mouse": mouse}))["acted"]
    if not isinstance(acted, dict):
        return acted == "done"
    for kind in ("mousePressed", "mouseReleased"):
        await browser.cdp_client.send.Input.dispatchMouseEvent(
            params={"type": kind, "button": "left", "clickCount": 1, **acted},
            session_id=session_id,
        )
    return True
