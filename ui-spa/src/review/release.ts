/**
 * The two ways the app lets a reviewed document leave the screen (ADR-013 decision 14).
 * Both are called ONLY from a control that is rendered where the view's `can_release` is
 * true. What leaves is the clinician's final text, byte for byte: no banner, no label,
 * no review mark, nothing added (safety case 7.4, hazard 4).
 */

export async function copyText(text: string): Promise<void> {
  await navigator.clipboard.writeText(text);
}

export function downloadText(text: string, filename: string): void {
  // The bytes are the UTF-8 of the final text and nothing else: no byte-order mark, no
  // newline change. Their SHA-256 is the REV# item's rev_final_sha256.
  const blob = new Blob([new TextEncoder().encode(text)], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
