"""Compare two export directories, ignoring non-deterministic fields (GUIDs, timestamps)."""

import os
import sys


BELEGLINK_COL = 19  # 0-indexed position of "Beleglink" in EXTF fields


def read_lines(path):
  with open(path, "r", encoding="latin1", errors="replace") as f:
    return f.readlines()


def normalize_extf_line(line, line_idx):
  """Normalize an EXTF CSV line for comparison."""
  if line_idx == 0:
    # Header line: zero out the timestamp field (index 5)
    parts = line.split(";")
    if len(parts) > 5:
      parts[5] = "__TIMESTAMP__"
    return ";".join(parts)

  if line_idx == 1:
    # Field names row — compare as-is
    return line

  # Data rows: zero out Beleglink column (index 19)
  parts = line.split(";")
  if len(parts) > BELEGLINK_COL:
    parts[BELEGLINK_COL] = "__BELEGLINK__"
  return ";".join(parts)


def compare_files(path_a, path_b, is_extf):
  lines_a = read_lines(path_a)
  lines_b = read_lines(path_b)

  if len(lines_a) != len(lines_b):
    return f"Line count differs: {len(lines_a)} vs {len(lines_b)}"

  diffs = []
  for i, (la, lb) in enumerate(zip(lines_a, lines_b)):
    if is_extf:
      la_norm = normalize_extf_line(la, i)
      lb_norm = normalize_extf_line(lb, i)
    else:
      la_norm = la
      lb_norm = lb

    if la_norm != lb_norm:
      diffs.append(f"  Line {i+1}:\n    ORI: {la.rstrip()}\n    NEW: {lb.rstrip()}")

  if diffs:
    return "\n".join(diffs)
  return None


def compare_dirs(dir_a, dir_b):
  all_ok = True

  for root, dirs, files in os.walk(dir_a):
    for f in sorted(files):
      if f.endswith((".pdf", ".zip", ".xml")):
        continue

      rel = os.path.relpath(os.path.join(root, f), dir_a)
      path_a = os.path.join(dir_a, rel)
      path_b = os.path.join(dir_b, rel)

      if not os.path.exists(path_b):
        print(f"MISSING in new: {rel}")
        all_ok = False
        continue

      is_extf = f.startswith("EXTF_")
      diff = compare_files(path_a, path_b, is_extf)
      if diff:
        print(f"DIFF {rel}:")
        print(diff)
        all_ok = False
      else:
        print(f"  OK  {rel}")

  # Check for extra files in new export
  for root, dirs, files in os.walk(dir_b):
    for f in sorted(files):
      if f.endswith((".pdf", ".zip", ".xml")):
        continue
      rel = os.path.relpath(os.path.join(root, f), dir_b)
      path_a = os.path.join(dir_a, rel)
      if not os.path.exists(path_a):
        print(f"EXTRA in new: {rel}")
        all_ok = False

  return all_ok


if __name__ == "__main__":
  if len(sys.argv) != 3:
    print(f"Usage: {sys.argv[0]} <dir_ori> <dir_new>")
    sys.exit(1)

  dir_a, dir_b = sys.argv[1], sys.argv[2]
  ok = compare_dirs(dir_a, dir_b)
  print()
  if ok:
    print("ALL FILES MATCH")
  else:
    print("DIFFERENCES FOUND")
  sys.exit(0 if ok else 1)
