/** The demo video for one minicode: `{id}` in the URL is replaced with the (URL-encoded) minicode id. */
export function demoVideoFor(demoVideoUrl: string, id: string): string {
  return demoVideoUrl.replaceAll("{id}", encodeURIComponent(id));
}
