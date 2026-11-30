/**
 * Keyboard shortcut guards shared by the top bar's search and the list shortcuts (Inbox, To-Do).
 * A shortcut never fires while someone is typing, and the list shortcuts stay out of the way of
 * an open dialog or menu.
 */

const TYPING_TAGS = new Set(['INPUT', 'TEXTAREA', 'SELECT']);

/** True for a text field, select, or anything editable: keys typed there are text, not shortcuts. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!target || typeof (target as Element).closest !== 'function') return false;
  const element = target as HTMLElement;
  if (TYPING_TAGS.has(element.tagName)) return true;
  if (element.isContentEditable) return true;
  // MUI's Select is a div with role="combobox"; a listbox or menu has keys of its own too.
  return Boolean(element.closest('[contenteditable="true"], [role="combobox"], [role="listbox"], [role="textbox"]'));
}

/** True while a dialog, drawer or menu is open on top of the page. */
export function isOverlayOpen(doc: Document = document): boolean {
  return Boolean(doc.querySelector('[role="dialog"], [role="alertdialog"], [role="menu"], [role="presentation"].MuiPopover-root'));
}

/** True when a list shortcut should leave this key alone. */
export function shouldIgnoreListShortcut(event: KeyboardEvent): boolean {
  if (event.defaultPrevented) return true;
  if (event.ctrlKey || event.metaKey || event.altKey) return true;
  if (isTypingTarget(event.target)) return true;
  const target = event.target as Element | null;
  if (target && typeof target.closest === 'function' && target.closest('[role="dialog"], [role="menu"]')) return true;
  return isOverlayOpen(target?.ownerDocument ?? document);
}
