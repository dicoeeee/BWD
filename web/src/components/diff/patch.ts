const escapes: Record<string, string> = {
  a: "\x07", b: "\b", t: "\t", n: "\n", v: "\v", f: "\f", r: "\r", '"': '"', "\\": "\\",
};
const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });

function decodePath(token: string) {
  if (!token.startsWith('"') || !token.endsWith('"')) return token;
  // Git quotes bytes. Decode adjacent octets together and never re-interpret an escaped backslash.
  return token.slice(1, -1).replace(/(?:\\[0-3][0-7]{2})+|\\(.)/g, (raw, key?: string) => {
    if (key !== undefined) return escapes[key] ?? raw;
    const bytes = raw.slice(1).split("\\").map(octal => parseInt(octal, 8));
    try {
      return utf8.decode(new Uint8Array(bytes));
    } catch {
      return raw; // Non-UTF-8 names must not collapse to the same replacement character.
    }
  });
}

function headerPath(line: string) {
  // GNU diff separates the optional timestamp with a tab. Keep spaces in paths.
  return decodePath(line.slice(4).split("\t", 1)[0]);
}

// Keep the patch intact for rendering. In metadata-only previews, show Unicode
// while keeping embedded quotes and control characters visibly escaped.
export function metadataPreview(patch: string) {
  return patch.replace(/^diff --git .+/, line =>
    line.replace(/"(?:[^"\\]|\\.)*"/g, token => JSON.stringify(decodePath(token))));
}

function targetPath(oldName: string, newName: string) {
  const deleted = newName === "/dev/null";
  const path = deleted ? oldName : newName;
  const prefixed = (oldName === "/dev/null" || oldName.startsWith("a/")) &&
    (deleted || newName.startsWith("b/"));
  return prefixed ? path.slice(2) : path;
}

function gitPath(line: string) {
  // A literal " b/" can occur inside either unquoted path. Match both names in full first.
  const same = /^diff --git a\/(.+) b\/\1$/.exec(line);
  if (same) return same[1];
  // Rename/copy headers may quote either side independently.
  const pair = /^diff --git ("(?:[^"\\]|\\.)*"|[^"]*?) ("(?:[^"\\]|\\.)*"|b\/.*)$/.exec(line);
  return pair ? targetPath(decodePath(pair[1]), decodePath(pair[2])) : "";
}

export function splitPatch(text: string) {
  const lines = text.replaceAll("\r\n", "\n").split("\n");
  const files: { repo: string; path: string; patch: string }[] = [];
  let repo = "";
  let path = "";
  let start = 0;
  let gitPreamble = false;
  let oldLeft = 0, newLeft = 0;

  function finish(end: number) {
    if (path) {
      const patch = lines.slice(start, end).join("\n") + (end < lines.length ? "\n" : "");
      files.push({ repo, path, patch });
    }
    path = "";
    gitPreamble = false;
    start = end;
  }

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    // Deleted "-- ..." followed by added "++ ..." is also spelled --- / +++.
    // While a hunk still owes lines, only the first character is structural.
    if (oldLeft || newLeft) {
      if (line.startsWith("\\ ")) continue;
      const prefix = line[0];
      if (prefix === " " || prefix === "-") oldLeft--;
      if (prefix === " " || prefix === "+") newLeft--;
      if (oldLeft < 0 || newLeft < 0 || ![" ", "-", "+"].includes(prefix)) return [];
      continue;
    }

    const hunk = /^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@/.exec(line);
    const destination = gitPreamble && /^(?:rename|copy) to (.+)$/.exec(line);
    if (hunk) {
      if (!path) return [];
      oldLeft = Number(hunk[1] ?? 1);
      newLeft = Number(hunk[2] ?? 1);
      gitPreamble = false;
    } else if (line.startsWith("# repo ")) {
      finish(i);
      repo = line.slice(7).trim();
      start = i + 1;
    } else if (line.startsWith("diff --git ")) {
      finish(i);
      path = gitPath(line);
      gitPreamble = true;
    } else if (destination) {
      // Extended headers give the unambiguous destination without a Git prefix.
      path = decodePath(destination[1]);
    } else if (line.startsWith("--- ") && lines[i + 1]?.startsWith("+++ ")) {
      const target = targetPath(headerPath(line), headerPath(lines[i + 1]));
      if (!gitPreamble || (path && path !== target && lines[i - 1].startsWith("new mode "))) finish(i);
      path = target;
      i++;
      gitPreamble = false;
    }
  }
  // A truncated preview cannot safely be interpreted as a complete hunk.
  if (oldLeft || newLeft) return [];
  finish(lines.length);
  return files;
}
