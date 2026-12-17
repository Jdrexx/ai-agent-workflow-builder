// Helpers shared by both demo pages.

const SVG_NS = "http://www.w3.org/2000/svg";

// 24px stroke icons. Static strings only: never interpolate user input here.
const ICON_PATHS = {
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
  parse:
    '<path d="M8 4H5v16h3M16 4h3v16h-3"/><path d="M9.5 9h5M9.5 12h5M9.5 15h3"/>',
  summarize: '<path d="M4 6h16M4 11h11M4 16h6"/><path d="m17 14 3 3-3 3"/>',
  export: '<path d="M12 15V3.5M7.5 8 12 3.5 16.5 8"/><path d="M5 13v7h14v-7"/>',
  file: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
  split: '<path d="M4 5h16M4 9h12M4 15h16M4 19h9"/>',
  markdown:
    '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 15V9l2.5 3L12 9v6M16.5 9v6M14.5 13l2 2 2-2"/>',
  up: '<path d="m6 15 6-6 6 6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  remove: '<path d="M6 6l12 12M18 6 6 18"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  alert: '<path d="M12 7v6"/><circle cx="12" cy="17" r="0.6"/>',
  play: '<path d="M8 5.5v13l10.5-6.5z"/>',
  retry: '<path d="M4 12a8 8 0 1 0 2.4-5.7"/><path d="M4 4.5v4h4"/>',
  download: '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5"/><path d="M5 19.5h14"/>',
};

export function icon(name) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.innerHTML = ICON_PATHS[name] ?? "";
  return svg;
}

// Turns FastAPI's validation errors into sentences a person can act on.
function describeDetail(detail, status) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    return detail
      .slice(0, 3)
      .map((item) => {
        const where = (item.loc ?? [])
          .filter((part) => part !== "body")
          .map((part, i, parts) =>
            typeof part === "number" && parts[i - 1] === "steps"
              ? `step ${part + 1}`
              : part === "steps"
                ? ""
                : String(part).replaceAll("_", " "),
          )
          .filter(Boolean)
          .join(" ");
        const message = String(item.msg ?? "is not valid").replace(
          /^Value error, /,
          "",
        );
        return where ? `${where}: ${message}` : message;
      })
      .join(". ");
  }
  return `The server could not complete the request (HTTP ${status}).`;
}

export async function request(path, { method = "GET", body } = {}) {
  let response;
  try {
    response = await fetch(path, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error(
      "Could not reach the local server. Check that it is still running.",
    );
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(describeDetail(data?.detail, response.status));
  }
  return data;
}

// Writes a status line built from plain text and chips.
// parts: strings, or { chip: text, tone: "ok" | "fail" }.
export function setStatus(element, parts, { error = false } = {}) {
  element.classList.toggle("is-error", error);
  element.replaceChildren(
    ...[parts].flat().map((part) => {
      if (typeof part === "string") return document.createTextNode(part);
      const chip = document.createElement("span");
      chip.className = `chip${part.tone ? ` chip-${part.tone}` : ""}`;
      if (part.icon) chip.append(icon(part.icon));
      chip.append(part.chip);
      return chip;
    }),
  );
}

export function plural(count, word) {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}
