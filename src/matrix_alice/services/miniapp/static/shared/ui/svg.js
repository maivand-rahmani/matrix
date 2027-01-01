// SVG wrapper for the static icon and weather drawing markup.
export const svg = (markup, box, cls) => {
  const holder = document.createElement("div");
  holder.innerHTML = '<svg viewBox="' + box + '"' + (cls ? ' class="' + cls + '"' : "") + ' fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + markup + "</svg>";
  return holder.firstChild;
};
