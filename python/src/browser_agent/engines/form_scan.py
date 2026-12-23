"""Read a form's questions inside the page and reach their controls, for ``form_filler``.

A long form is one list of questions to a person, but a wall of small controls to an agent
that sees a part of the page at a time. This fixed script pairs every control with its
question. It returns text, states and places, and changes nothing unless asked.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

_SCAN = r"""(command) => {
  const clean = text => (text || '').replace(/\s+/g, ' ').trim();
  const roots = [document];
  for (let i = 0; i < roots.length && roots.length < 200; i++)
    for (const element of roots[i].querySelectorAll('*'))
      if (element.shadowRoot) roots.push(element.shadowRoot);
  const all = selector => roots.flatMap(root => [...root.querySelectorAll(selector)]);
  const boxed = element => !!element && getComputedStyle(element).visibility !== 'hidden' &&
    [...element.getClientRects()].some(box => box.width > 1 && box.height > 1);
  const byIds = (element, name) => clean((element.getAttribute(name) || '').split(/\s+/)
    .map(id => id && element.getRootNode().getElementById?.(id)?.textContent || '').join(' '));
  const labels = control => control.labels?.length ? [...control.labels]
    : [control.closest('label')].filter(Boolean);
  const seen = control => boxed(control) || labels(control).some(boxed);
  const off = control => control.matches(':disabled') || control.readOnly === true ||
    ['aria-disabled', 'aria-readonly'].some(n => control.getAttribute(n) === 'true');
  const skipped = control => !!control.closest(
    'nav,[role=navigation],[role=search],[role=banner],[aria-hidden=true]');
  const after = (first, second) => !!(first.compareDocumentPosition(second) & 4);

  // A label can wrap its field, whose own text (such as a list's options) is not its name.
  const labelText = control => clean(labels(control).map(label => {
    const walker = document.createTreeWalker(label, NodeFilter.SHOW_TEXT), parts = [];
    while (walker.nextNode())
      if (!control.contains(walker.currentNode)) parts.push(walker.currentNode.data);
    return parts.join(' ');
  }).join(' '));
  const caption = control => clean(control.getAttribute('aria-label')) ||
    byIds(control, 'aria-labelledby') ||
    labelText(control) ||
    clean(control.innerText || control.textContent) || clean(control.title) ||
    (control.matches('input') ? clean(control.value) : '');
  // The closest heading or legend before a control, without leaving its own block.
  const heading = control => {
    let node = control;
    for (let level = 0; level < 12 && node; level++) {
      const parent = node.parentElement || node.getRootNode().host;
      if (!parent || parent === document.body || parent.matches?.('form')) break;
      const before = [...parent.querySelectorAll('h1,h2,h3,h4,h5,h6,legend,[role=heading]')]
        .filter(e => after(e, control) && clean(e.textContent));
      if (before.length) return clean(before[before.length - 1].textContent);
      node = parent;
    }
    return '';
  };
  const block = control => clean(control.closest('[role=listitem],fieldset')
    ?.querySelector('[role=heading],legend')?.textContent);
  const titleOf = (box, members, own) => {
    const name = (box && (byIds(box, 'aria-labelledby') ||
      clean(box.getAttribute('aria-label')))) || own;
    // A row of a grid is only clear together with the question above the grid.
    const above = block(members[0]);
    const text = name && above && !above.includes(name) && !name.includes(above)
      ? `${above} – ${name}` : name || above || heading(members[0]) ||
        clean((members[0].name || '').replace(/[_-]+/g, ' ')) || 'Question';
    return {title: text.replace(/\s*\*+$/, '').slice(0, 400), star: /\*$/.test(text)};
  };
  const needed = (box, members) => [box, ...members].some(e => e && (e.required === true ||
    e.getAttribute('aria-required') === 'true'));

  const questions = [];
  const add = (kind, members, box, own, extra) => {
    const usable = members.filter(e => seen(e) && !off(e));
    if (!usable.length || skipped(members[0])) return;
    const {title, star} = titleOf(box, members, own);
    questions.push({kind, title, required: star || needed(box, members), controls: members,
      options: [], value: [], ...extra});
  };
  const isOn = control => control.matches('input') ? control.checked
    : control.getAttribute('aria-checked') === 'true';
  const choices = (kind, members, box, own = '') => {
    const names = members.map(caption);
    add(kind, members, box, own, {options: names, value: names.filter((_, i) => isOn(members[i]))});
  };

  const groups = new Map();
  const collect = (key, control, box) => {
    if (!groups.has(key)) groups.set(key, {box, members: []});
    groups.get(key).members.push(control);
  };
  for (const e of all('input[type=radio]')) {
    const box = e.closest('[role=radiogroup],fieldset');
    const form = e.form ? [...document.forms].indexOf(e.form) : 'none';
    collect(e.name ? `radio ${form} ${e.name}` : box || e.parentElement, e, box);
  }
  for (const e of all('[role=radio]:not(input)')) {
    const box = e.closest('[role=radiogroup]');
    if (box) collect(box, e, box);
  }
  for (const {box, members} of groups.values()) choices('one', members, box);
  groups.clear();
  for (const e of all('input[type=checkbox]:not([role=switch]),[role=checkbox]:not(input)')) {
    const box = e.closest('[role=group],[role=list][aria-labelledby],fieldset');
    collect(box || (e.name && all(`input[type=checkbox][name="${CSS.escape(e.name)}"]`).length > 1
      ? `check ${e.name}` : e), e, box);
  }
  for (const {box, members} of groups.values())
    choices('many', members, box, box || members.length > 1 ? '' : caption(members[0]));

  for (const e of all('select')) {
    const options = [...e.options].filter(o => !o.disabled && o.value !== '');
    const chosen = [...e.selectedOptions].filter(o => o.value !== '');
    add(e.multiple ? 'hand' : 'select', [e], null, clean(e.getAttribute('aria-label')) ||
      byIds(e, 'aria-labelledby') || labelText(e),
      {options: options.map(o => clean(o.label || o.text)), value: chosen.map(o => clean(o.text))});
  }
  const popup = e => {
    const id = e.getAttribute('aria-controls') || e.getAttribute('aria-owns');
    return id ? e.getRootNode().getElementById?.(id.split(/\s+/)[0]) : null;
  };
  const optionName = e => clean(e.getAttribute('aria-label') || e.innerText || e.textContent);
  const isPlaceholder = e => e.getAttribute('data-value') === '' || !optionName(e);
  const menus = all('[role=listbox],[role=combobox]:not(input),[aria-haspopup=listbox]:not(input)');
  const popups = new Set(menus.map(popup).filter(Boolean));
  for (const e of menus) {
    if (popups.has(e) || menus.some(other => other !== e && other.contains(e))) continue;
    const list = popup(e) || e;
    const found = [...list.querySelectorAll('[role=option]')].filter(o => !isPlaceholder(o));
    const chosen = found.filter(o => o.getAttribute('aria-selected') === 'true').map(optionName);
    const label = e.matches('[role=listbox]') ? '' : clean(e.innerText);
    const shown = /^(select|choose|pick|please|-)|(…|\.\.\.)$/i.test(label) ? '' : label;
    const multiple = list.getAttribute('aria-multiselectable') === 'true';
    add(multiple ? 'hand' : 'menu', [e], e, '', {options: [...new Set(found.map(optionName))],
      value: chosen.length ? [...new Set(chosen)] : [shown].filter(Boolean)});
  }

  const TYPED = ['text', 'email', 'tel', 'url', 'number', 'textarea'];
  const SET = ['date', 'time', 'month', 'week', 'datetime-local'];
  for (const e of all('input,textarea')) {
    if (['radio', 'checkbox', 'hidden', 'submit', 'button', 'reset', 'image', 'search']
      .includes(e.type)) continue;
    const words = [e.name, e.id, e.getAttribute('aria-label')].join(' ');
    const secret = e.type === 'password' || (e.autocomplete || '').startsWith('cc-') ||
      /card.?number|\bcvv|\bcvc/i.test(words);
    // These need their own tool, an approval or a look at suggestions.
    const kind = secret || e.getAttribute('role') === 'combobox' ||
      ['list', 'both'].includes(e.getAttribute('aria-autocomplete')) ? 'hand'
      : TYPED.includes(e.type) ? (e.type === 'textarea' ? 'long' : 'text')
      : SET.includes(e.type) ? 'set' : 'hand';
    const own = byIds(e, 'aria-labelledby') || labelText(e) ||
      clean(e.getAttribute('aria-label')) || (block(e) || heading(e) ? '' : clean(e.placeholder));
    add(kind, [e], null, own, {format: SET.includes(e.type) ? e.type : e.type === 'number' ?
      'number' : '', limit: e.maxLength > 0 ? e.maxLength : 0,
      value: secret || !e.value ? [] : [e.value]});
  }
  questions.sort((a, b) => after(a.controls[0], b.controls[0]) ? -1 : 1);
  const plain = ({controls, ...question}) => question;

  if (command.title === undefined) {
    const last = questions[questions.length - 1]?.controls[0];
    const form = last?.closest('form,[role=form]');
    const buttons = !last ? [] : all('button,[role=button],input[type=submit]').filter(e =>
      boxed(e) && !off(e) && (after(last, e) || form?.contains(e)) &&
      !e.hasAttribute('aria-haspopup') &&
      !questions.some(q => q.controls.some(c => c.contains(e) || e.contains(c))));
    if (command.button !== undefined) {
      const named = buttons.filter(e => caption(e) === command.button);
      if (named.length !== 1) return null;
      named[0].scrollIntoView({block: 'center', behavior: 'instant'});
      return named[0];
    }
    return JSON.stringify({url: location.href, title: document.title,
      questions: questions.map(plain),
      buttons: [...new Set(buttons.map(caption).filter(Boolean))].slice(0, 8)});
  }

  const same = questions.filter(q => q.title === command.title && q.kind === command.kind);
  const question = same[command.occurrence];
  if (!question) return JSON.stringify({acted: 'gone'});
  const control = question.controls[0];
  let target = control;
  if (command.option !== undefined) {
    if (question.kind === 'menu') {
      // An open menu can be a copy of the list somewhere else in the page.
      const open = all('[role=option]').filter(e => !isPlaceholder(e) && boxed(e));
      const found = open.filter(e => optionName(e) === command.option);
      target = found.find(e => control.contains(e) || popup(control)?.contains(e)) || found[0];
      if (!target) return JSON.stringify({acted: 'closed', question: plain(question),
        open: [...new Set(open.map(optionName))].slice(0, 60)});
    } else target = question.controls[question.options.indexOf(command.option)];
    if (!target) return JSON.stringify({acted: 'gone'});
  }
  const visible = boxed(target) ? target : labels(target).find(boxed) || target;
  let acted = null;
  if (command.act === 'place') {
    const at = visible.getBoundingClientRect();
    if (at.top < innerHeight * 0.12 || at.bottom > innerHeight * 0.8)
      visible.scrollIntoView({block: question.kind === 'menu' && command.option !== undefined
        ? 'nearest' : 'center', behavior: 'instant'});
    const area = visible.getBoundingClientRect();
    const point = {x: area.x + Math.min(area.width / 2, 120), y: area.y + area.height / 2};
    let hit = document.elementFromPoint(point.x, point.y);
    while (hit?.shadowRoot?.elementFromPoint(point.x, point.y) &&
      hit.shadowRoot.elementFromPoint(point.x, point.y) !== hit)
      hit = hit.shadowRoot.elementFromPoint(point.x, point.y);
    const nested = hit?.closest?.('a,button');
    const free = !!hit && (visible.contains(hit) || hit.contains(visible)) &&
      (!nested || nested.contains(visible));
    acted = {box: {x: area.x, y: area.y, width: area.width, height: area.height},
      point: free ? point : null};
  } else if (command.act === 'press') {
    target.click();
    acted = 'done';
  } else if (command.act === 'focus') {
    control.focus({preventScroll: true});
    control.select?.();
    acted = control.getRootNode().activeElement === control ? 'done' : 'covered';
  } else if (command.act === 'set') {
    if (question.kind === 'select') {
      const index = [...control.options].findIndex(o => !o.disabled && o.value !== '' &&
        clean(o.label || o.text) === command.value);
      if (index < 0) return JSON.stringify({acted: 'gone'});
      control.selectedIndex = index;
    } else {
      // The prototype's setter, so frameworks that track the value notice the change.
      const proto = control.tagName === 'TEXTAREA' ? HTMLTextAreaElement : HTMLInputElement;
      Object.getOwnPropertyDescriptor(proto.prototype, 'value').set.call(control, command.value);
    }
    for (const type of ['input', 'change'])
      control.dispatchEvent(new Event(type, {bubbles: true}));
    acted = 'done';
  } else if (command.act === 'leave') {
    control.blur?.();
    acted = 'done';
  }
  return JSON.stringify({acted, question: plain(question)});
}"""


class FormQuestion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")
    # one, many: visible options; select, menu: a list that opens; text, long: typed;
    # set: a date or time; hand: left to the ordinary actions.
    kind: str
    title: str
    required: bool = False
    options: tuple[str, ...] = ()
    value: tuple[str, ...] = ()
    # The input type where the notation matters, such as date or number.
    format: str = ""
    limit: int = 0


class FormPage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")
    url: str
    title: str
    questions: tuple[FormQuestion, ...] = Field(default=())
    buttons: tuple[str, ...] = ()


class FormPageCalls:
    """The fixed script, run in the task's current page."""

    def __init__(self, browser: Any, session_id: str) -> None:
        self._client = browser.cdp_client
        self.session_id = session_id

    @classmethod
    async def open(cls, browser: Any) -> FormPageCalls:
        page = await browser.get_current_page()
        if page is None:
            raise RuntimeError("The task has no open page.")
        return cls(browser, await page.session_id)

    async def _evaluate(self, command: dict[str, object], *, by_value: bool) -> dict[str, Any]:
        result = await self._client.send.Runtime.evaluate(
            params={
                "expression": f"({_SCAN})({json.dumps(command)})",
                "returnByValue": by_value,
            },
            session_id=self.session_id,
        )
        if "exceptionDetails" in result:
            raise RuntimeError("The form on this page could not be read.")
        return result["result"]

    async def scan(self) -> FormPage:
        return FormPage.model_validate_json((await self._evaluate({}, by_value=True))["value"])

    async def ask(self, command: dict[str, object]) -> dict[str, Any]:
        return json.loads((await self._evaluate(command, by_value=True))["value"])

    async def button(self, name: str) -> int | None:
        """The one button of the form with this name, scrolled into view."""
        found = await self._evaluate({"button": name}, by_value=False)
        if "objectId" not in found:
            return None
        described = await self._client.send.DOM.describeNode(
            params={"objectId": found["objectId"]}, session_id=self.session_id
        )
        await self._client.send.Runtime.releaseObject(
            params={"objectId": found["objectId"]}, session_id=self.session_id
        )
        return int(described["node"]["backendNodeId"])

    async def click(self, x: float, y: float) -> None:
        for kind in ("mousePressed", "mouseReleased"):
            await self._client.send.Input.dispatchMouseEvent(
                params={"type": kind, "button": "left", "clickCount": 1, "x": x, "y": y},
                session_id=self.session_id,
            )

    async def type(self, text: str) -> None:
        """Replace the selected content of the focused field."""
        if text:
            await self._client.send.Input.insertText(
                params={"text": text}, session_id=self.session_id
            )

    async def key(self, name: str, code: int) -> None:
        for kind in ("rawKeyDown", "keyUp"):
            await self._client.send.Input.dispatchKeyEvent(
                params={"type": kind, "key": name, "code": name, "windowsVirtualKeyCode": code},
                session_id=self.session_id,
            )
