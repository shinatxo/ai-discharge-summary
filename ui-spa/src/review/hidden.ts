/**
 * A hidden character is drawn as its control picture (W10 PR B; the author's ruling 9 of
 * 13 Dec 2026, on the proposal in the plan).
 *
 * A value the draft wrote can hold a tab, a line break or another control character. A
 * text box shows a tab as a gap, drops a line break from what it shows while the state
 * behind it keeps it, and shows most of the others as nothing. So the screen could send a
 * value the clinician never saw, and the clinician could not find the character the
 * server refuses. Here each control character (below U+0020, and U+007F) is drawn as ONE
 * visible character, its Unicode control picture, and a picture in a box reads back as
 * the character it stands for:
 *
 *     tab  ␉ (U+2409)     line break  ␤ (U+2424)     delete  ␡ (U+2421)
 *     any other one: U+2400 + its code (a carriage return is ␍, a bell is ␇)
 *
 * One for one, both ways, so what is drawn is what is sent, and deleting a picture
 * deletes the character. No words are added to the screen. The cost, accepted: a control
 * picture typed into one of these boxes is read as its character, which the server then
 * refuses in a field or in the advice.
 *
 * Not control characters to the server's check, and so left as they are: U+0085, U+2028
 * and U+2029.
 */

const LINE_BREAK = '\n';
const PICTURE_OF_LINE_BREAK = '␤';       // SYMBOL FOR NEWLINE
const PICTURE_OF_DELETE = '␡';           // SYMBOL FOR DELETE
const FIRST_PICTURE = 0x2400;                 // SYMBOL FOR NULL; then one per code up to U+241F

// Unicode Bidi_Control. Show the logical order of the digits. A marker left
// in an editor is decoded before sending, so the service will still refuse it.
const DIRECTION = /[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/;

export function hasDirectionControl(value: string): boolean {
  return DIRECTION.test(value);
}

export function visibleDirection(value: string): string {
  return value.replace(new RegExp(DIRECTION, 'g'), (c) =>
    '⟦U+' + c.charCodeAt(0).toString(16).toUpperCase().padStart(4, '0') + '⟧');
}

export function readDirection(value: string): string {
  return value.replace(/⟦U\+([0-9A-F]{4})⟧/g, (token, hex: string) => {
    const c = String.fromCharCode(parseInt(hex, 16));
    return DIRECTION.test(c) ? c : token;
  });
}

function pictureOf(character: string): string {
  if (character === LINE_BREAK) return PICTURE_OF_LINE_BREAK;
  const code = character.charCodeAt(0);
  return code === 0x7f ? PICTURE_OF_DELETE : String.fromCharCode(FIRST_PICTURE + code);
}

function characterOf(picture: string): string {
  if (picture === PICTURE_OF_LINE_BREAK) return LINE_BREAK;
  if (picture === PICTURE_OF_DELETE) return '\u007f';
  return String.fromCharCode(picture.charCodeAt(0) - FIRST_PICTURE);
}

/** `value` as a box shows it: each control character as its picture. `keepLineBreaks`: for a
 *  box of several lines (the advice), where a line break is a line break on the screen. */
export function shown(value: string, options: { keepLineBreaks?: boolean } = {}): string {
  // eslint-disable-next-line no-control-regex
  return visibleDirection(value).replace(/[\u0000-\u001f\u007f]/g, (c) => (options.keepLineBreaks && c === LINE_BREAK ? c : pictureOf(c)));
}

/** True when `value` holds a control character (below U+0020, or U+007F). `allowLineBreaks`:
 *  for a box of several lines, where a line break is not one.
 *
 *  THE SCREEN NEVER CHANGES SUCH A VALUE (Codex round 1 on PR #25, P1 1; the author's ruling 1
 *  of 13 Dec 2026). The screen copies Python's strip to decide what is empty and what has
 *  changed, and Python's strip removes a tab and a line break from the ends of a value. So a
 *  tab alone was sent as no value at all, and a tab after an unchanged value as no change.
 *  A value for which this is true is sent exactly, compared to the letter, and so always
 *  sent as an edit when it was typed: the server's typed check is what refuses it. */
export function holdsControl(value: string, options: { allowLineBreaks?: boolean } = {}): boolean {
  // eslint-disable-next-line no-control-regex
  return (options.allowLineBreaks ? /[\u0000-\u0009\u000b-\u001f\u007f]/ : /[\u0000-\u001f\u007f]/).test(value);
}

/** What was typed into a box, as the value it stands for: each picture as its character. */
export function typed(value: string): string {
  return readDirection(value).replace(/[␀-␟␡␤]/g, characterOf);
}
