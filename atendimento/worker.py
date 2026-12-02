"""Avisos sem conteúdo de conversa. O trabalho durável fica no PostgreSQL."""

import asyncio
import time

from pydantic import BaseModel
from vercel.queue import Topic, send, subscribe

from . import store


class Aviso(BaseModel):
    versao: int = 1


fila = Topic[Aviso]("atendimento-pendente")


def drain():
    started = time.monotonic()
    for _ in range(12):
        if not store.process_one():
            return False
        if time.monotonic() - started > 40:
            break
    return True


async def wake():
    await send(fila, Aviso())


@subscribe(topic=fila, consumer_group="atendimento")
async def consumir(aviso: Aviso):
    if await asyncio.to_thread(drain):
        await wake()
