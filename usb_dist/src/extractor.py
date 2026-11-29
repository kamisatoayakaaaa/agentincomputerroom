"""Extract Java compilation units without asking a model for structured JSON.

Preferred input: ```java // File: Animal.java followed by the full source.
Public API: extract_java_files(), write_files(). No third-party dependencies.
This is a conservative lexical helper, not a complete Java parser.
"""

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Dict, List, Mapping, Optional


class ExtractionError(ValueError):
    """Output cannot be mapped to unambiguous, safe Java source files."""


_IDENT = r"(?:[^\W\d]|[$_])[\w$]*"
_MODIFIERS = r"public|protected|private|abstract|final|static|strictfp|sealed|non-sealed"
_TYPE = re.compile(
    r"(?<![\w$])(?P<mods>(?:(?:" + _MODIFIERS + r")\s+)*)"
    r"(?P<kind>@interface|class|interface|enum|record)\s+(?P<name>" + _IDENT + r")"
)
_FENCE = re.compile(
    r"^[ \t]*```(?P<info>[^\r\n]*)\r?\n(?P<body>.*?)^[ \t]*```[ \t]*$",
    re.MULTILINE | re.DOTALL,
)
_MARKER = re.compile(r"^[ \t]*//[ \t]*(?:File|Filename)[ \t]*:[ \t]*(.+?)[ \t]*$", re.I | re.M)
_PACKAGE = re.compile(r"\bpackage\s+(" + _IDENT + r"(?:\s*\.\s*" + _IDENT + r")*)\s*;")
_SOURCE_START = re.compile(
    r"^[ \t]*(?:package\s+|import\s+|//|/\*|@[\w$]|"
    r"(?:(?:" + _MODIFIERS + r")\s+)*(?:class|interface|enum|record)\s+)", re.M
)
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
_RESERVED.update("COM" + str(i) for i in range(1, 10))
_RESERVED.update("LPT" + str(i) for i in range(1, 10))
_RESERVED.update(prefix + digit for prefix in ("COM", "LPT") for digit in "¹²³")


@dataclass(frozen=True)
class JavaType:
    name: str
    kind: str
    is_public: bool
    start: int
    body_start: int
    body_end: Optional[int]


def _noncode_spans(source: str):
    """Yield literal/comment spans, distinguishing actual line comments."""
    i = 0
    while i < len(source):
        start = i
        kind = "literal"
        if source.startswith("//", i):
            kind = "line_comment"
            end = source.find("\n", i)
            i = len(source) if end < 0 else end
        elif source.startswith("/*", i):
            kind = "block_comment"
            end = source.find("*/", i + 2)
            i = len(source) if end < 0 else end + 2
        elif source.startswith('"""', i):
            i += 3
            while i < len(source):
                if source[i] == "\\":
                    i += 2
                elif source.startswith('"""', i):
                    i += 3
                    break
                else:
                    i += 1
        elif source[i] in "\"'":
            quote = source[i]
            i += 1
            while i < len(source) and source[i] not in "\r\n":
                if source[i] == "\\":
                    i += 2
                elif source[i] == quote:
                    i += 1
                    break
                else:
                    i += 1
        else:
            i += 1
            continue
        yield start, min(i, len(source)), kind


def mask_java_noncode(source: str) -> str:
    """Blank comments/string/char literals, preserving offsets and newlines."""
    chars = list(source)
    for start, end, _ in _noncode_spans(source):
        for j in range(start, end):
            if chars[j] not in "\r\n":
                chars[j] = " "
    return "".join(chars)


def _file_markers(source: str):
    line_starts = {start for start, _, kind in _noncode_spans(source) if kind == "line_comment"}
    masked = mask_java_noncode(source)
    return [match for match in _MARKER.finditer(source)
            if match.start() + match.group(0).index("//") in line_starts
            and masked[:match.start()].count("{") == masked[:match.start()].count("}")]


def java_types(source: str) -> List[JavaType]:
    """Return only top-level types; nested/public types do not name files."""
    masked = mask_java_noncode(source)
    result = []
    cursor = depth = 0
    for match in _TYPE.finditer(masked):
        segment = masked[cursor:match.start()]
        depth += segment.count("{") - segment.count("}")
        cursor = match.start()
        if depth != 0:
            continue
        opening = masked.find("{", match.end())
        closing = None
        if opening >= 0:
            balance = 1
            pos = opening + 1
            while pos < len(masked):
                balance += (masked[pos] == "{") - (masked[pos] == "}")
                if balance == 0:
                    closing = pos + 1
                    break
                pos += 1
        result.append(JavaType(
            match.group("name"), match.group("kind"),
            "public" in match.group("mods").split(), match.start(), opening, closing,
        ))
    return result


def java_package(source: str) -> str:
    match = _PACKAGE.search(mask_java_noncode(source))
    return re.sub(r"\s+", "", match.group(1)) if match else ""


def validate_java_path(name: str) -> str:
    """Validate against Windows rules even when developing on another OS."""
    if not isinstance(name, str) or not name.strip():
        raise ExtractionError("Java 文件名不能为空。")
    normalized = name.replace("\\", "/")
    parts = normalized.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ExtractionError("禁止绝对路径、空路径段或目录穿越: " + name)
    if not normalized.endswith(".java"):
        raise ExtractionError("只能写入 .java 文件: " + name)
    for index, part in enumerate(parts):
        identifier = part[:-5] if index == len(parts) - 1 else part
        if not re.fullmatch(_IDENT, identifier) or identifier.upper() in _RESERVED:
            raise ExtractionError("不支持的 Java/Windows 路径: " + name)
    return PurePosixPath(*parts).as_posix()


def _clean_raw(text: str) -> str:
    start = _SOURCE_START.search(text)
    if start:
        text = text[start.start():]
    declarations = java_types(text)
    if declarations and declarations[-1].body_end is not None and not _file_markers(text):
        # Strip prose after the final balanced top-level declaration only for
        # unfenced fallback input. Incomplete source is left for javac to report.
        text = text[:declarations[-1].body_end]
    return text.strip()


def extract_java_files(
    text: str, default_filename: Optional[str] = None, max_files: int = 4,
) -> Dict[str, str]:
    """Extract complete units, preferring explicit // File: markers.

    Unlabelled units use their sole public type, then their first top-level
    type, then default_filename. Ambiguous output raises ExtractionError so
    the caller can request a correction instead of silently losing a class.
    """
    if max_files < 1:
        raise ValueError("max_files 必须大于 0")
    if not isinstance(text, str) or not text.strip():
        raise ExtractionError("模型输出为空。")
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    fences = list(_FENCE.finditer(text))
    if re.search(r"^[ \t]*```", _FENCE.sub("", text), re.M):
        raise ExtractionError("Markdown 代码围栏未闭合，请输出完整 Java 代码块。")
    chunks = []
    for fence in fences:
        info = fence.group("info").strip()
        if info and not re.match(r"java(?:\s|$)", info, re.I):
            continue
        body = fence.group("body")
        inline = re.match(r"java\s+(//\s*(?:File|Filename)\s*:.*)$", info, re.I)
        if inline:
            body = inline.group(1) + "\n" + body
        chunks.append(body)
    if not fences:
        if "```" in text:
            raise ExtractionError("Markdown 代码围栏未闭合，请输出完整 Java 代码块。")
        chunks = [_clean_raw(text)]
    if not chunks:
        raise ExtractionError("未找到 Java 代码块。")

    files: Dict[str, str] = {}
    seen = set()

    def add(source: str, explicit_name: Optional[str] = None) -> None:
        source = source.strip() + "\n"
        declarations = java_types(source)
        public = [decl for decl in declarations if decl.is_public]
        if len(public) > 1:
            raise ExtractionError("一个代码单元包含多个 public 类型，请用 // File: 分开。")
        if not mask_java_noncode(source).strip():
            raise ExtractionError("Java 文件内容为空。")
        if explicit_name:
            name = explicit_name.strip().strip('`"\'')
        elif public or declarations:
            typename = (public or declarations)[0].name
            package = java_package(source)
            name = (package.replace(".", "/") + "/" if package else "") + typename + ".java"
        elif default_filename:
            name = default_filename
        else:
            raise ExtractionError("无法推断文件名，请提供 // File: ClassName.java。")
        name = validate_java_path(name)
        if public and PurePosixPath(name).stem != public[0].name:
            raise ExtractionError("文件名与 public 类型不一致: " + name + " / " + public[0].name)
        if name.casefold() in seen:
            raise ExtractionError("重复文件名或 Windows 大小写冲突: " + name)
        if len(files) >= max_files:
            raise ExtractionError("Java 文件数量超过限制: " + str(max_files))
        seen.add(name.casefold())
        files[name] = source

    for chunk in chunks:
        markers = _file_markers(chunk)
        if markers:
            if mask_java_noncode(chunk[:markers[0].start()]).strip():
                raise ExtractionError("首个 // File: 之前存在源码，请把声明放到对应文件标记之后。")
            for i, marker in enumerate(markers):
                end = markers[i + 1].start() if i + 1 < len(markers) else len(chunk)
                add(chunk[marker.end():end], marker.group(1))
        else:
            add(chunk)
    return files


def write_files(files: Mapping[str, str], workspace: Path, *, overwrite: bool = False) -> List[Path]:
    """Preflight every path, then atomically replace each UTF-8 file.

    Atomicity is per file, not for the entire batch. Callers should allocate
    a distinct task directory and preserve the original assignment/tests.
    """
    root = Path(workspace).resolve()
    planned = []
    seen = set()
    for name, source in files.items():
        safe = validate_java_path(name)
        if safe.casefold() in seen:
            raise ExtractionError("Windows 大小写路径冲突: " + name)
        seen.add(safe.casefold())
        if not isinstance(source, str) or not source.strip():
            raise ExtractionError("Java 文件内容为空: " + name)
        target = root.joinpath(*PurePosixPath(safe).parts)
        try:
            # resolve() also follows Windows directory junctions, which older
            # Python versions do not classify as symbolic links.
            target.resolve().relative_to(root)
        except ValueError:
            raise ExtractionError("目标路径越出任务目录: " + name) from None
        for part in (target,) + tuple(target.parents):
            if part == root:
                break
            if part.is_symlink():
                raise ExtractionError("禁止通过符号链接写入: " + str(part))
        if target.exists():
            if not target.is_file():
                raise IsADirectoryError(str(target))
            if not overwrite:
                raise FileExistsError("文件已存在；保留原件或显式使用 overwrite=True: " + str(target))
        planned.append((target, source))
    root.mkdir(parents=True, exist_ok=True)
    for target, source in planned:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                             dir=target.parent, prefix=".java-write-", delete=False) as stream:
                temp_name = stream.name
                stream.write(source.replace("\r\n", "\n"))
            os.replace(temp_name, target)
        finally:
            if temp_name and os.path.exists(temp_name):
                os.unlink(temp_name)
    return [target for target, _ in planned]
