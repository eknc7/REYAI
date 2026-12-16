"""Türkçe kullanıcı cümlesini beyaz listedeki güvenli bir komuta çeviren yönlendirici."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from llm_interface import LLMClient, LLMClientError

ALLOWED_COMMANDS = frozenset({"help", "list-allowed", "read", "history", "write", "replace"})

ROUTER_SYSTEM_PROMPT = """Sen bir yerel dosya asistanı komut yönlendiricisisin.
Kullanıcının Türkçe cümlesini SADECE aşağıdaki tek JSON nesnesine çevir, başka hiçbir metin yazma:
{"command": "<komut>", "args": ...}

İzin verilen komutlar (yalnızca bunları kullan):
- "help": yardım metni isterse. args = ""
- "list-allowed": izinli klasörleri görmek isterse. args = ""
- "read": bir dosyayı okumak isterse. args = "<dosya yolu>"
- "history": komut geçmişini görmek isterse. args = "" veya pozitif sayı (örn. "10")
- "write": dosya oluşturmak veya üzerine yazmak isterse. args = {"path": "<dosya yolu>", "content": "<metin>"}
- "replace": dosyada metin değiştirmek isterse. args = {"path": "<dosya yolu>", "old": "<eski metin>", "new": "<yeni metin>"}

Yasak olanlar:
- "undo", "allow", "exit", dosya silme, shell/PowerShell çalıştırma KESİNLİKLE yasaktır.
- İstek yasaklı veya belirsizse: {"command": "unknown", "args": ""} döndür."""


@dataclass(frozen=True)
class RouteResult:
    """Türkçe komut çözümleme sonucu."""

    ok: bool
    command: str | None
    args: str
    resolved_line: str | None
    error: str | None
    raw_response: str
    tokens: tuple[str, ...] = ()


def _extract_json_text(raw: str) -> str:
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        return fence.group(1).strip()
    return text


def _quote_arg(value: str) -> str:
    return '"' + value.replace('"', "") + '"'


class CommandRouter:
    """Kullanıcı cümlesini yalnızca beyaz listedeki komutlara eşler.

    Onay fonksiyonu almaz; write/replace dahil onay her zaman REPL'deki
    insan onay kapısından geçer.
    """

    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm

    def route(self, user_text: str, allowed_dirs: list[Path] | None = None) -> RouteResult:
        cleaned_input = user_text.strip()
        if not cleaned_input:
            return RouteResult(
                ok=False,
                command=None,
                args="",
                resolved_line=None,
                error="Komutu anlayamadım: boş istek.",
                raw_response="",
            )

        dirs_hint = ", ".join(str(d) for d in (allowed_dirs or [])) or "(yok)"
        prompt = (
            f"İzinli klasörler: {dirs_hint}\n"
            f"Kullanıcı isteği: {cleaned_input}\n"
            'Yanıtı yalnızca {"command": "...", "args": ...} JSON olarak ver.'
        )

        try:
            raw = self.llm.generate(prompt=prompt, system_prompt=ROUTER_SYSTEM_PROMPT)
        except LLMClientError as exc:
            return RouteResult(
                ok=False,
                command=None,
                args="",
                resolved_line=None,
                error=str(exc),
                raw_response="",
            )

        try:
            parsed = json.loads(_extract_json_text(raw))
        except json.JSONDecodeError:
            return RouteResult(
                ok=False,
                command=None,
                args="",
                resolved_line=None,
                error="Komutu anlayamadım.",
                raw_response=raw,
            )

        if not isinstance(parsed, dict):
            return RouteResult(
                ok=False,
                command=None,
                args="",
                resolved_line=None,
                error="Komutu anlayamadım.",
                raw_response=raw,
            )

        raw_cmd = parsed.get("command")
        if not isinstance(raw_cmd, str):
            return RouteResult(
                ok=False,
                command=None,
                args="",
                resolved_line=None,
                error="Komutu anlayamadım.",
                raw_response=raw,
            )

        cmd = raw_cmd.strip().lower()
        if cmd not in ALLOWED_COMMANDS:
            return RouteResult(
                ok=False,
                command=None,
                args="",
                resolved_line=None,
                error="Komutu anlayamadım.",
                raw_response=raw,
            )

        raw_args = parsed.get("args", "")

        if cmd in {"help", "list-allowed"}:
            if not isinstance(raw_args, str):
                return RouteResult(
                    ok=False,
                    command=None,
                    args="",
                    resolved_line=None,
                    error="Komutu anlayamadım.",
                    raw_response=raw,
                )
            return RouteResult(
                ok=True,
                command=cmd,
                args=raw_args.strip(),
                resolved_line=cmd,
                error=None,
                raw_response=raw,
                tokens=(cmd,),
            )

        if cmd == "read":
            if not isinstance(raw_args, str) or not raw_args.strip() or "\n" in raw_args or "\r" in raw_args:
                return RouteResult(
                    ok=False,
                    command=None,
                    args="",
                    resolved_line=None,
                    error="Komutu anlayamadım.",
                    raw_response=raw,
                )
            target = raw_args.strip()
            return RouteResult(
                ok=True,
                command=cmd,
                args=target,
                resolved_line=f"read {_quote_arg(target)}",
                error=None,
                raw_response=raw,
                tokens=("read", target),
            )

        if cmd == "history":
            if not isinstance(raw_args, str):
                return RouteResult(
                    ok=False,
                    command=None,
                    args="",
                    resolved_line=None,
                    error="Komutu anlayamadım.",
                    raw_response=raw,
                )
            args = raw_args.strip()
            if args:
                if not args.isdigit() or int(args) <= 0:
                    return RouteResult(
                        ok=False,
                        command=None,
                        args="",
                        resolved_line=None,
                        error="Komutu anlayamadım.",
                        raw_response=raw,
                    )
                return RouteResult(
                    ok=True,
                    command=cmd,
                    args=args,
                    resolved_line=f"history {args}",
                    error=None,
                    raw_response=raw,
                    tokens=("history", args),
                )
            return RouteResult(
                ok=True,
                command=cmd,
                args="",
                resolved_line="history",
                error=None,
                raw_response=raw,
                tokens=("history",),
            )

        if cmd == "write":
            path = ""
            content: object = None
            if isinstance(raw_args, dict):
                path = str(raw_args.get("path", "")).strip()
                content = raw_args.get("content")
            elif isinstance(raw_args, list) and len(raw_args) == 2:
                path = str(raw_args[0]).strip()
                content = raw_args[1]
            if not path or "\n" in path or "\r" in path or not isinstance(content, str):
                return RouteResult(
                    ok=False,
                    command=None,
                    args="",
                    resolved_line=None,
                    error="Komutu anlayamadım.",
                    raw_response=raw,
                )
            return RouteResult(
                ok=True,
                command=cmd,
                args=path,
                resolved_line=f"write {_quote_arg(path)} ({len(content)} karakter)",
                error=None,
                raw_response=raw,
                tokens=("write", path, content),
            )

        # replace
        path = ""
        old_text: object = None
        new_text: object = None
        if isinstance(raw_args, dict):
            path = str(raw_args.get("path", "")).strip()
            old_text = raw_args.get("old")
            new_text = raw_args.get("new")
        elif isinstance(raw_args, list) and len(raw_args) == 3:
            path = str(raw_args[0]).strip()
            old_text = raw_args[1]
            new_text = raw_args[2]
        if (
            not path
            or "\n" in path
            or "\r" in path
            or not isinstance(old_text, str)
            or not old_text
            or not isinstance(new_text, str)
        ):
            return RouteResult(
                ok=False,
                command=None,
                args="",
                resolved_line=None,
                error="Komutu anlayamadım.",
                raw_response=raw,
            )
        return RouteResult(
            ok=True,
            command=cmd,
            args=path,
            resolved_line=f"replace {_quote_arg(path)}",
            error=None,
            raw_response=raw,
            tokens=("replace", path, old_text, new_text),
        )
