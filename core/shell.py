"""
Выполнение shell-команд внутри контейнера (команда !ai sh).

ВНИМАНИЕ: команда выполняется с теми же правами, что и сам процесс бота —
видит файловую систему, переменные окружения (включая API-ключи), сеть.
Включается только явно через SHELL_EXEC_ENABLED=true. Подробнее — docs/shell.md.
"""
import asyncio
from dataclasses import dataclass

MAX_OUTPUT_CHARS = 3500


@dataclass
class ShellResult:
    display_text: str  # текст для отправки в чат (может быть обрезан)
    full_output: str   # полный вывод (для вложения файлом если не влез)
    truncated: bool    # True если вывод был обрезан


async def run(cmd: str, timeout: int) -> ShellResult:
    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        text = f"⏱️ Команда прервана по таймауту ({timeout}с)"
        return ShellResult(display_text=text, full_output=text, truncated=False)

    body = out.decode(errors="replace").strip() or "(пустой вывод)"
    footer = f"\n\n[exit code: {proc.returncode}]"
    full_output = f"$ {cmd}\n\n{body}{footer}"

    if len(full_output) <= MAX_OUTPUT_CHARS:
        return ShellResult(display_text=full_output, full_output=full_output, truncated=False)

    truncated_body = body[:MAX_OUTPUT_CHARS - 200]
    display_text = f"$ {cmd}\n\n{truncated_body}\n… обрезано, полный вывод — файлом ниже{footer}"
    return ShellResult(display_text=display_text, full_output=full_output, truncated=True)
