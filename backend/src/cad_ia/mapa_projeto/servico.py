"""Cola do mapa do projeto com o núcleo: geração (determinística + IA em segundo plano), fusão que preserva o
que o usuário confirmou, revalidação por versão, CRUD e controle de uma geração por projeto de cada vez."""

from __future__ import annotations

import asyncio
import difflib
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from cad_ia import armazenamento as arm
from cad_ia import config
from cad_ia.documento import abrir_documento
from cad_ia.documento.documento import normalizar
from cad_ia.documento.geometria import texto_puro
from cad_ia.documento.indice_servico import indice_de
from cad_ia.mapa_projeto import deterministico as D
from cad_ia.mapa_projeto import leitura_ia as L
from cad_ia.mapa_projeto import repositorio as R
from cad_ia.mapa_projeto import util as U
from cad_ia.mapa_projeto.esquema import (
    MAX_CONVENCAO,
    MAX_DESCRICAO,
    MAX_NOME,
    TIPOS_ZONA,
    Convencao,
    Criterio,
    Descartado,
    MapaProjeto,
    ReferenciaNomeada,
    Zona,
)
from cad_ia.mapa_projeto.referencias import cor_de, handles_do_criterio, medir

log = logging.getLogger("cad_ia.mapa_projeto")

MAX_ZONAS = 150
MAX_REFS = 40
MAX_CONVS = 30


def _agora() -> str:
    return arm.agora().isoformat()


# ------------------------------------------------------------------ leitura/gravação com trava


def obter(projeto_id: str) -> MapaProjeto:
    """Mapa do projeto (vazio, estado 'pendente', se ainda não existe). Não grava."""
    arm.obter_projeto(projeto_id)  # 404 se o projeto não existe
    return R.carregar(projeto_id) or MapaProjeto()


def mutar(projeto_id: str, fn: Callable[[MapaProjeto], None]) -> MapaProjeto:
    """Lê-modifica-grava sob a trava do projeto (edições do usuário e da geração não se atropelam)."""
    with arm.trava_projeto(projeto_id):
        m = obter(projeto_id)
        fn(m)
        m.atualizado_em = _agora()
        R.salvar(projeto_id, m)
        return m


# ------------------------------------------------------------------ fusão


def protegida(x) -> bool:
    return bool(x.confirmada or x.origem == "usuario")


def _mesma_zona(a: Zona, b: Zona) -> bool:
    ca, cb = U.caixa(a.caixa) if a.caixa else None, U.caixa(b.caixa) if b.caixa else None
    if ca is None or cb is None:
        return U.chave(a.nome) == U.chave(b.nome)
    v = U.iou(ca, cb)
    return v > 0.8 or (v > 0.25 and U.chave(a.nome) == U.chave(b.nome))


def _descartada(mapa: MapaProjeto, tipo: str, nome: str, caixa) -> bool:
    k = U.chave(nome)
    cx = U.caixa(caixa) if caixa else None
    for d in mapa.descartados:
        if d.tipo != tipo or d.chave != k:
            continue
        dc = U.caixa(d.caixa) if d.caixa else None
        if cx is None or dc is None or U.iou(cx, dc) > 0.25:
            return True
    return False


def fundir(mapa: MapaProjeto, novo: MapaProjeto, manter_ia: bool = False) -> None:
    """Aplica os candidatos do passo determinístico. Nunca toca o que é do usuário ou está confirmado;
    substitui o resto (de origem ia/deterministica), reaproveitando ids quando é o mesmo item."""
    prot = [z for z in mapa.zonas if protegida(z)]
    velhas = [z for z in mapa.zonas if not protegida(z) and not (manter_ia and z.origem == "ia")]
    manter = [z for z in mapa.zonas if not protegida(z) and manter_ia and z.origem == "ia"]
    resultado = prot + manter
    for cand in novo.zonas:
        if any(_mesma_zona(cand, p) for p in prot + manter) or _descartada(mapa, "zona", cand.nome, cand.caixa):
            continue
        ant = next((a for a in velhas if _mesma_zona(a, cand)), None)
        if ant is not None:
            velhas.remove(ant)
            cand.id = ant.id
        else:
            cand.id = mapa.novo_id("Z")
        resultado.append(cand)
    mapa.zonas = resultado[:MAX_ZONAS]

    prot_r = [r for r in mapa.referencias if protegida(r)]
    velhas_r = [r for r in mapa.referencias if not protegida(r) and not (manter_ia and r.origem == "ia")]
    manter_r = [r for r in mapa.referencias if not protegida(r) and manter_ia and r.origem == "ia"]
    res_r = prot_r + manter_r
    for cand in novo.referencias:
        if any(U.chave(cand.nome) == U.chave(p.nome) or _mesmo_criterio(cand.criterio, p.criterio) for p in res_r) or _descartada(mapa, "referencia", cand.nome, None):
            continue
        ant = next((a for a in velhas_r if U.chave(a.nome) == U.chave(cand.nome) or _mesmo_criterio(a.criterio, cand.criterio)), None)
        if ant is not None:
            velhas_r.remove(ant)
            cand.id = ant.id
        else:
            cand.id = mapa.novo_id("R")
        res_r.append(cand)
    mapa.referencias = res_r[:MAX_REFS]

    prot_c = [c for c in mapa.convencoes if protegida(c)]
    manter_c = [c for c in mapa.convencoes if not protegida(c) and manter_ia and c.origem == "ia"]
    res_c = prot_c + manter_c
    for cand in novo.convencoes:
        if any(U.chave(cand.texto) == U.chave(p.texto) for p in res_c) or _descartada(mapa, "convencao", cand.texto, None):
            continue
        cand.id = mapa.novo_id("C")
        res_c.append(cand)
    mapa.convencoes = res_c[:MAX_CONVS]
    mapa.unidade, mapa.fator_m = novo.unidade, novo.fator_m
    mapa.avisos = list(novo.avisos)


def _mesmo_criterio(a: Criterio, b: Criterio) -> bool:
    return sorted(map(str.casefold, a.camadas)) == sorted(map(str.casefold, b.camadas)) and a.cor == b.cor and (a.tipo_linha or "") == (b.tipo_linha or "")


def _nome_parecido(a: str, b: str) -> bool:
    ka, kb = U.chave(a), U.chave(b)
    return bool(ka and kb) and (ka == kb or difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.86)


def _pode_renomear(z: Zona, novo: str) -> bool:
    """O rótulo do desenho é a melhor evidência: a IA só renomeia quando ACRESCENTA ao nome do rótulo
    (Galpão -> Galpão manutenção) ou quando o nome veio de um palpite fraco; trocar por outro nome é ignorado."""
    if not z.evidencia or z.confianca < 0.6 or z.origem == "ia":
        return True
    return set(U.chave(z.nome).split()) <= set(U.chave(novo).split())


def aplicar_ia(mapa: MapaProjeto, res: L.ResultadoIA, doc=None, limite_area: float = 0.0) -> dict:
    """Aplica as decisões da leitura com IA ao mapa (que já tem os candidatos). Itens protegidos não mudam."""
    votos: dict[str, dict[str, int]] = {}
    n_nova = n_ren = n_conf = n_desc = 0
    for _n, d in res.zonas:
        if d.id:
            z = mapa.zona(d.id)
            if z is None or protegida(z):
                continue
            v = votos.setdefault(z.id, {"confirmar": 0, "descartar": 0})
            if d.acao == "descartar":
                v["descartar"] += 1
                continue
            v["confirmar"] += 1
            if d.acao == "renomear" and d.nome and U.chave(d.nome) != U.chave(z.nome) and _pode_renomear(z, d.nome):
                z.nome_original = z.nome_original or z.nome
                z.nome, z.origem = d.nome, "ia"
                if d.descricao:
                    z.descricao = d.descricao
                n_ren += 1
            else:
                n_conf += 1
            z.confianca = round(max(z.confianca, min(0.95, d.confianca if d.confianca > 0 else 0.8), 0.8), 2)
            if d.tipo in TIPOS_ZONA:
                z.tipo = d.tipo
            if d.caixa and z.aproximada and z.caixa and U.iou(U.caixa(d.caixa), U.caixa(z.caixa)) >= 0.15:
                z.caixa = list(d.caixa)
            continue
        # zona nova (o modelo inventa "hachura", "bloco de notas"...: tipo 'outro' só vale se vier de código)
        cx = U.caixa(d.caixa)
        if cx is None or not d.nome or d.tipo not in TIPOS_ZONA or d.tipo == "outro":
            continue
        if limite_area and U.area(cx) > limite_area:  # "o terreno todo" não ajuda a localizar nada
            continue
        # o modelo local erra coordenadas lendo a régua: uma zona "nova" com o nome (ou quase: erro de digitação) de um
        # candidato vindo do rótulo do desenho é o próprio candidato, e a posição do rótulo vale mais que a do modelo
        parecido = next((z for z in mapa.zonas if z.caixa and z.evidencia and not protegida(z) and _nome_parecido(z.nome, d.nome)), None)
        if parecido is not None:
            if U.chave(parecido.nome) != U.chave(d.nome) and parecido.nome_original is None:
                parecido.nome_original, parecido.nome, parecido.origem = parecido.nome, d.nome, "ia"
            parecido.confianca = round(max(parecido.confianca, min(0.95, d.confianca)), 2)
            if d.tipo in TIPOS_ZONA and d.tipo != "outro":
                parecido.tipo = d.tipo
            continue
        existente = next((z for z in mapa.zonas if z.caixa and U.chave(z.nome) == U.chave(d.nome) and
                          (U.iou(cx, U.caixa(z.caixa)) > 0.15 or U.distancia(cx, U.caixa(z.caixa)) <= 0.05 * max(cx[2] - cx[0], cx[3] - cx[1]))), None)
        if existente is not None:
            if not protegida(existente):  # mesma zona vista em outro ladrilho: une as caixas
                existente.caixa = U.arred(U.uniao(U.caixa(existente.caixa), cx))
                existente.confianca = round(max(existente.confianca, d.confianca), 2)
                existente.aproximada = False
                if d.descricao and not existente.descricao:
                    existente.descricao = d.descricao
            continue
        if any(protegida(z) and z.caixa and U.iou(cx, U.caixa(z.caixa)) > 0.6 for z in mapa.zonas):
            continue
        if _descartada(mapa, "zona", d.nome, cx) or len(mapa.zonas) >= MAX_ZONAS:
            continue
        # equivalente por posição a um candidato (mesma área, nome diferente): o modelo está renomeando
        mapa.zonas.append(Zona(
            id=mapa.novo_id("Z"), nome=d.nome, tipo=d.tipo if d.tipo in TIPOS_ZONA else "outro", caixa=U.arred(cx),
            descricao=d.descricao, origem="ia", confianca=round(d.confianca, 2),
        ))
        n_nova += 1
    for zid, v in votos.items():
        z = mapa.zona(zid)
        if z is not None and v["descartar"] > v["confirmar"] and not protegida(z):
            mapa.zonas.remove(z)
            n_desc += 1
    # referências
    n_ref = 0
    for x in res.referencias:
        if x.id:
            r = mapa.referencia(x.id)
            if r is not None and not protegida(r):
                # o nome "linha cinza (camada)" é o que o usuário diz: a leitura da IA entra como apelido, não troca o nome
                if U.chave(x.nome) != U.chave(r.nome) and x.nome not in r.aliases:
                    r.aliases = (r.aliases + [x.nome])[:4]
                if x.descricao and not r.descricao.startswith("camada"):
                    r.descricao = x.descricao
            continue
        if len(mapa.referencias) >= MAX_REFS or doc is None:
            continue
        crit = Criterio(camadas=x.camadas, cor=cor_de(x.cor), caixa=U.arred(x.caixa) if x.caixa else None)
        if any(U.chave(r.nome) == U.chave(x.nome) or _mesmo_criterio(r.criterio, crit) for r in mapa.referencias) or _descartada(mapa, "referencia", x.nome, None):
            continue
        m = medir(doc, crit, mapa.fator_m)
        if m["n"] == 0:
            continue
        mapa.referencias.append(ReferenciaNomeada(
            id=mapa.novo_id("R"), nome=x.nome, criterio=crit, descricao=x.descricao, origem="ia",
            n=m["n"], caixa=m["caixa"], comprimento_m=m["comprimento_m"],
        ))
        n_ref += 1
    n_conv = 0
    for t in res.convencoes:
        if len(mapa.convencoes) >= MAX_CONVS or any(U.chave(c.texto) == U.chave(t) for c in mapa.convencoes) or _descartada(mapa, "convencao", t, None):
            continue
        mapa.convencoes.append(Convencao(id=mapa.novo_id("C"), texto=t, origem="ia"))
        n_conv += 1
    return {"novas": n_nova, "renomeadas": n_ren, "confirmadas": n_conf, "descartadas": n_desc, "referencias": n_ref, "convencoes": n_conv}


# ------------------------------------------------------------------ revalidação por versão


def revalidar(mapa: MapaProjeto, doc, versao: int) -> bool:
    """Confere por código o que o mapa diz contra a versão `versao`. Zona cujo rótulo/conteúdo sumiu fica
    'verificar'; contornos e nomes permanecem. Devolve True se algo mudou."""
    mudou = False
    for z in mapa.zonas:
        ok = True
        if z.evidencia:
            vivos = [h for h in z.evidencia if h in doc.entidades_msp]
            ok = bool(vivos)
            ref = z.nome_original or (z.nome if z.origem == "deterministica" else None)
            if ok and ref:
                palavras = set(U.chave(ref).split())
                texto = " ".join(U.chave(_texto(doc, h)) for h in vivos)
                ok = palavras <= set(texto.split()) if palavras else True
        elif z.caixa and z.origem != "usuario":
            cx = U.caixa(z.caixa)
            ok = bool(cx) and bool(doc.consultar(cx, limite=1, precisa=False)[0])
        if z.verificar == (not ok):
            continue
        z.verificar = not ok
        mudou = True
    for r in mapa.referencias:
        m = medir(doc, r.criterio, mapa.fator_m)
        novo = (m["n"], m["caixa"], m["comprimento_m"], m["n"] == 0)
        if (r.n, r.caixa, r.comprimento_m, r.verificar) != novo:
            r.n, r.caixa, r.comprimento_m, r.verificar = novo
            mudou = True
    if mapa.versao_validada != versao:
        mapa.versao_validada = versao
        mudou = True
    return mudou


def _texto(doc, h: str) -> str:
    try:
        return texto_puro(doc.entidades_msp[h])
    except Exception:  # noqa: BLE001
        return ""


def estado(projeto_id: str) -> dict:
    """Mapa + situação da geração, revalidado para a versão atual (sem IA). Para a rota GET."""
    proj = arm.obter_projeto(projeto_id)
    m = obter(projeto_id)
    ativo = em_execucao(projeto_id)
    if m.estado == "gerando" and not ativo:  # processo anterior caiu no meio
        m = mutar(projeto_id, lambda x: _estado(x, "falhou", "a leitura foi interrompida (o servidor reiniciou); tente de novo"))
    if (m.zonas or m.referencias) and m.versao_validada != proj.versao_atual:
        try:
            doc = abrir_documento(projeto_id, proj.versao_atual)
            m = mutar(projeto_id, lambda x: revalidar(x, doc, proj.versao_atual))
        except Exception:  # noqa: BLE001
            log.warning("mapa do projeto: revalidação falhou", exc_info=True)
    return {"mapa": m, "em_execucao": ativo, "versao_atual": proj.versao_atual,
            "defasado": bool(m.versao_origem and m.versao_origem != proj.versao_atual)}


def _estado(m: MapaProjeto, estado_: str, motivo: str = "") -> None:
    m.estado, m.motivo = estado_, motivo  # type: ignore[assignment]


# ------------------------------------------------------------------ provedor


def obter_provedores() -> dict:
    from cad_ia.ia.provedores import provedores

    return provedores()


async def escolher_provedor(automatico: bool = False, provedor: str | None = None):
    """Leitura disparada pelo usuário: o `provedor` pedido, senão CAD_IA_PROVEDOR_MAPA, o do plano (barato), depois local e
    claude-rapido (nunca o Opus, a menos que seja pedido). Leitura AUTOMÁTICA (importação): SÓ o `local`, para nunca gastar
    a assinatura sem pedido; se ele estiver fora, o mapa fica só determinístico."""
    provs = obter_provedores()
    cadeia: list[str] = []
    if automatico:
        origem: tuple = ("local",)
    else:
        origem = ((provedor or "").strip().lower(), os.environ.get("CAD_IA_PROVEDOR_MAPA", "").strip().lower(), config.PROVEDOR_PLANO or "", "local", "claude-rapido")
    for i in origem:
        if i and i not in cadeia:
            cadeia.append(i)
    for i in cadeia:
        p = provs.get(i)
        if p is None or not getattr(p, "suporta_plano", False):
            continue
        try:
            if (await p.disponibilidade()).disponivel:
                return p
        except Exception:  # noqa: BLE001
            continue
    return None


# ------------------------------------------------------------------ geração em segundo plano


@dataclass
class _Job:
    projeto_id: str
    automatico: bool = False
    provedor: str | None = None
    cancelar: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None


_jobs: dict[str, _Job] = {}
_trava_jobs = threading.Lock()


def em_execucao(projeto_id: str) -> bool:
    with _trava_jobs:
        j = _jobs.get(projeto_id)
        return bool(j and j.thread is not None and j.thread.is_alive()) or (j is not None and j.thread is None)


def cancelar(projeto_id: str) -> bool:
    with _trava_jobs:
        j = _jobs.get(projeto_id)
    if j is None:
        return False
    j.cancelar.set()
    return True


def _segundo_plano() -> bool:
    return os.environ.get("CAD_IA_MAPA_SEGUNDO_PLANO", "1") != "0"


def iniciar(projeto_id: str, so_deterministico: bool = False, versao: int | None = None, automatico: bool = False, provedor: str | None = None) -> MapaProjeto:
    """Dispara a geração. Levanta Conflito se já há uma em andamento neste projeto.
    Com CAD_IA_MAPA_SEGUNDO_PLANO=0 (testes) roda na hora."""
    arm.obter_projeto(projeto_id)
    with _trava_jobs:
        antigo = _jobs.get(projeto_id)
        if antigo is not None and (antigo.thread is None or antigo.thread.is_alive()):
            raise arm.Conflito("já há uma leitura do projeto em andamento")
        job = _Job(projeto_id, automatico=automatico, provedor=provedor)
        _jobs[projeto_id] = job
    def marcar(m: MapaProjeto) -> None:
        if not so_deterministico:
            _estado(m, "gerando", "")
        m.progresso = type(m.progresso)()

    mutar(projeto_id, marcar)
    if _segundo_plano():
        job.thread = threading.Thread(target=_rodar, args=(job, so_deterministico, versao), name=f"mapa-{projeto_id}", daemon=True)
        job.thread.start()
    else:
        job.thread = None
        _rodar(job, so_deterministico, versao)
    return obter(projeto_id)


def _rodar(job: _Job, so_det: bool, versao: int | None) -> None:
    pid = job.projeto_id
    try:
        _rodar_interno(job, so_det, versao)
    except Exception as e:  # noqa: BLE001 - a leitura nunca derruba o servidor
        log.warning("mapa do projeto %s: leitura falhou", pid, exc_info=True)
        try:
            mutar(pid, lambda m: _estado(m, "falhou", f"erro inesperado: {type(e).__name__}"))
        except Exception:  # noqa: BLE001
            pass
    finally:
        with _trava_jobs:
            if job.thread is None and _jobs.get(pid) is job:  # execução síncrona (testes): libera na hora
                _jobs.pop(pid, None)


def _rodar_interno(job: _Job, so_det: bool, versao: int | None) -> None:
    pid = job.projeto_id
    doc = abrir_documento(pid, versao)
    ind = indice_de(doc)
    novo = D.calcular(doc, ind, doc.versao)

    def det(m: MapaProjeto) -> None:
        fundir(m, novo, manter_ia=so_det)
        m.versao_origem = doc.versao
        m.versao_validada = doc.versao
        if so_det and m.estado in ("pendente", "gerando"):
            _estado(m, "so_deterministico", "leitura com IA não pedida")
        m.progresso = type(m.progresso)()

    mutar(pid, det)
    if so_det:
        return
    if job.cancelar.is_set():
        mutar(pid, lambda m: _estado(m, "cancelado", "cancelada antes de começar"))
        return

    async def tudo():
        prov = await escolher_provedor(job.automatico, job.provedor)
        if prov is None:
            return None, None
        atual = obter(pid)

        async def renderizar(caixa, largura):
            from cad_ia.render import renderizar as rend

            return await asyncio.to_thread(rend, pid, caixa, largura, None, None, doc.versao)

        def prog(feito: int, total: int) -> None:
            mutar(pid, lambda m: setattr(m, "progresso", type(m.progresso)(feito=feito, total=total)))

        return prov, await L.ler(doc, ind, atual, prov, renderizar, cancelado=job.cancelar.is_set, ao_progresso=prog)

    prov, res = asyncio.run(tudo())
    if prov is None or res is None:
        mutar(pid, lambda m: _estado(m, "so_deterministico", "o modelo local não está disponível (a leitura automática não usa o Claude); só o passo determinístico. Use 'Ler o projeto' para escolher outro" if job.automatico else "nenhum provedor de IA com visão está disponível; só o passo determinístico"))
        return

    def fim(m: MapaProjeto) -> None:
        resumo = aplicar_ia(m, res, doc, limite_area=res.area_maxima)
        m.uso = res.uso
        m.progresso = type(m.progresso)()
        if res.cancelado:
            _estado(m, "cancelado", "leitura cancelada; o que já foi lido foi aproveitado")
        elif not res.ladrilhos:
            _estado(m, "falhou", res.erro or "o modelo não devolveu respostas válidas")
        else:
            m.gerado_em = _agora()
            ign = res.uso.ladrilhos_ignorados
            _estado(m, "pronto", f"{ign} região(ões) ignorada(s) por resposta inválida" if ign else "")
        m.avisos = [a for a in m.avisos if not a.startswith("IA:")] + [f"IA: {resumo}"]

    mutar(pid, fim)


# ------------------------------------------------------------------ projetos anteriores ao mapa


def garantir_deterministico(projeto_id: str, teto_s: float = 10.0) -> bool:
    """Projeto importado antes do mapa existir: ganha o passo determinístico (rápido, sem IA) no primeiro pedido de IA ou na
    primeira abertura da gaveta. Espera no máximo `teto_s`; em falha ou estouro segue sem mapa (a geração continua em
    segundo plano). Nunca levanta. Respeita CAD_IA_MAPA_AUTO=0. Devolve True se o mapa tem zonas ao final."""
    try:
        if os.environ.get("CAD_IA_MAPA_AUTO", "1") == "0":
            return False
        m = R.carregar(projeto_id)
        if m is not None and (m.zonas or m.estado != "pendente" or em_execucao(projeto_id)):
            return bool(m.zonas)
        if em_execucao(projeto_id):
            return False
        iniciar(projeto_id, so_deterministico=True)
        with _trava_jobs:
            j = _jobs.get(projeto_id)
        if j is not None and j.thread is not None:
            j.thread.join(teto_s)
        m = R.carregar(projeto_id)
        return bool(m and m.zonas)
    except Exception:  # noqa: BLE001
        log.warning("mapa do projeto %s: passo determinístico preguiçoso falhou", projeto_id, exc_info=True)
        return False


# ------------------------------------------------------------------ gancho da importação


def agendar_na_importacao(documento) -> None:
    """Chamado pela importação (em segundo plano, depois do índice). Nunca levanta, nunca atrasa quem importa."""
    try:
        if os.environ.get("CAD_IA_MAPA_AUTO", "1") == "0":
            return
        pid = getattr(documento, "projeto_id", None)
        if not pid:
            return
        iniciar(pid, automatico=True)
    except Exception:  # noqa: BLE001
        log.warning("mapa do projeto: não consegui agendar a leitura", exc_info=True)


# ------------------------------------------------------------------ CRUD


def _tipo(t: str | None) -> str:
    return t if t in TIPOS_ZONA else "outro"


def _caixa_ok(c) -> list[float]:
    cx = U.caixa(c)
    if cx is None or U.area(cx) <= 0:
        raise arm.ErroEntrada("a caixa precisa ter x0,y0,x1,y1 com área maior que zero")
    return U.arred(cx)


def _poligono_ok(p) -> list[list[float]]:
    try:
        pts = [[round(float(a), 3), round(float(b), 3)] for a, b in p]
    except (TypeError, ValueError):
        raise arm.ErroEntrada("polígono inválido: use [[x, y], ...]") from None
    if len(pts) < 3 or len(pts) > 200:
        raise arm.ErroEntrada("o polígono precisa de 3 a 200 pontos")
    return pts


def _nome_ok(n) -> str:
    s = U.sanear(n, MAX_NOME)
    if not s:
        raise arm.ErroEntrada("informe um nome")
    return s


def criar_zona(projeto_id: str, nome: str, caixa=None, poligono=None, tipo: str | None = None, descricao: str = "") -> Zona:
    if caixa is None and poligono is None:
        raise arm.ErroEntrada("informe a caixa ou o polígono da zona")
    pol = _poligono_ok(poligono) if poligono is not None else None
    cx = _caixa_ok(caixa) if caixa is not None else _caixa_ok([min(p[0] for p in pol), min(p[1] for p in pol), max(p[0] for p in pol), max(p[1] for p in pol)])  # type: ignore[union-attr]
    saida: list[Zona] = []

    def f(m: MapaProjeto) -> None:
        if len(m.zonas) >= MAX_ZONAS:
            raise arm.ErroEntrada(f"o mapa já tem {MAX_ZONAS} zonas")
        z = Zona(id=m.novo_id("Z"), nome=_nome_ok(nome), tipo=_tipo(tipo), caixa=cx, poligono=pol,
                 descricao=U.sanear(descricao, MAX_DESCRICAO), origem="usuario", confirmada=True, confianca=1.0)
        m.zonas.append(z)
        m.descartados = [d for d in m.descartados if not (d.tipo == "zona" and d.chave == U.chave(z.nome))]
        saida.append(z)

    mutar(projeto_id, f)
    return saida[0]


def atualizar_zona(projeto_id: str, zid: str, campos: dict) -> Zona:
    def f(m: MapaProjeto) -> None:
        z = m.zona(zid)
        if z is None:
            raise arm.NaoEncontrado(f"zona não encontrada: {zid}")
        editou = False
        if "nome" in campos:
            novo = _nome_ok(campos["nome"])
            if novo != z.nome:
                z.nome_original = z.nome_original or z.nome
                z.nome, editou = novo, True
        if "tipo" in campos and campos["tipo"] != z.tipo:
            z.tipo, editou = _tipo(campos["tipo"]), True
        if "descricao" in campos:
            z.descricao, editou = U.sanear(campos["descricao"], MAX_DESCRICAO), True
        if "caixa" in campos and campos["caixa"] is not None:
            z.caixa, z.aproximada, editou = _caixa_ok(campos["caixa"]), False, True
        if "poligono" in campos:
            z.poligono = _poligono_ok(campos["poligono"]) if campos["poligono"] else None
            editou = True
        if editou:
            z.origem, z.confirmada, z.verificar = "usuario", True, False
        if "confirmada" in campos:
            z.confirmada = bool(campos["confirmada"])
            if z.confirmada:
                z.verificar = False
        if "verificar" in campos and not campos["verificar"]:
            z.verificar = False

    m = mutar(projeto_id, f)
    return m.zona(zid)  # type: ignore[return-value]


def excluir_zona(projeto_id: str, zid: str) -> None:
    def f(m: MapaProjeto) -> None:
        z = m.zona(zid)
        if z is None:
            raise arm.NaoEncontrado(f"zona não encontrada: {zid}")
        m.zonas.remove(z)
        if z.origem != "usuario":
            m.descartados.append(Descartado(tipo="zona", chave=U.chave(z.nome), caixa=z.caixa))

    mutar(projeto_id, f)


def _criterio(campos: dict, base: Criterio | None = None) -> Criterio:
    c = (base or Criterio()).model_copy(deep=True)
    if "camadas" in campos:
        c.camadas = [U.sanear(x, 80) for x in (campos["camadas"] or []) if U.sanear(x, 80)][:8]
    if "cor" in campos:
        c.cor = cor_de(campos["cor"])
    if "tipo_linha" in campos:
        c.tipo_linha = U.sanear(campos["tipo_linha"], 40).upper() or None
    if "tipos" in campos:
        c.tipos = [str(t).upper()[:20] for t in (campos["tipos"] or [])][:8]
    if "caixa" in campos:
        c.caixa = _caixa_ok(campos["caixa"]) if campos["caixa"] else None
    if not (c.camadas or c.cor is not None or c.tipo_linha or c.caixa):
        raise arm.ErroEntrada("a referência precisa de camada, cor, tipo de linha ou caixa")
    return c


def criar_referencia(projeto_id: str, nome: str, campos: dict, descricao: str = "") -> ReferenciaNomeada:
    crit = _criterio(campos)
    doc = abrir_documento(projeto_id)
    medida = medir(doc, crit, obter(projeto_id).fator_m)
    if medida["n"] == 0:
        raise arm.ErroEntrada("nenhuma entidade do desenho casa com esse critério")
    saida: list[ReferenciaNomeada] = []

    def f(m: MapaProjeto) -> None:
        if len(m.referencias) >= MAX_REFS:
            raise arm.ErroEntrada(f"o mapa já tem {MAX_REFS} referências")
        r = ReferenciaNomeada(id=m.novo_id("R"), nome=_nome_ok(nome), criterio=crit, descricao=U.sanear(descricao, MAX_DESCRICAO),
                              origem="usuario", confirmada=True, n=medida["n"], caixa=medida["caixa"], comprimento_m=medida["comprimento_m"])
        m.referencias.append(r)
        saida.append(r)

    mutar(projeto_id, f)
    return saida[0]


def atualizar_referencia(projeto_id: str, rid: str, campos: dict) -> ReferenciaNomeada:
    medida: dict = {}

    def f(m: MapaProjeto) -> None:
        r = m.referencia(rid)
        if r is None:
            raise arm.NaoEncontrado(f"referência não encontrada: {rid}")
        editou = False
        if "nome" in campos:
            r.nome, editou = _nome_ok(campos["nome"]), True
        if "descricao" in campos:
            r.descricao, editou = U.sanear(campos["descricao"], MAX_DESCRICAO), True
        if any(k in campos for k in ("camadas", "cor", "tipo_linha", "tipos", "caixa")):
            r.criterio = _criterio(campos, r.criterio)
            md = medir(abrir_documento(projeto_id), r.criterio, m.fator_m)
            if md["n"] == 0:
                raise arm.ErroEntrada("nenhuma entidade do desenho casa com esse critério")
            r.n, r.caixa, r.comprimento_m, r.verificar = md["n"], md["caixa"], md["comprimento_m"], False
            editou = True
        if editou:
            r.origem, r.confirmada = "usuario", True
        if "confirmada" in campos:
            r.confirmada = bool(campos["confirmada"])
        medida["r"] = r

    mutar(projeto_id, f)
    return medida["r"]


def excluir_referencia(projeto_id: str, rid: str) -> None:
    def f(m: MapaProjeto) -> None:
        r = m.referencia(rid)
        if r is None:
            raise arm.NaoEncontrado(f"referência não encontrada: {rid}")
        m.referencias.remove(r)
        if r.origem != "usuario":
            m.descartados.append(Descartado(tipo="referencia", chave=U.chave(r.nome)))

    mutar(projeto_id, f)


def criar_convencao(projeto_id: str, texto: str) -> Convencao:
    saida: list[Convencao] = []

    def f(m: MapaProjeto) -> None:
        t = U.sanear(texto, MAX_CONVENCAO)
        if not t:
            raise arm.ErroEntrada("informe o texto da convenção")
        if len(m.convencoes) >= MAX_CONVS:
            raise arm.ErroEntrada(f"o mapa já tem {MAX_CONVS} convenções")
        c = Convencao(id=m.novo_id("C"), texto=t, origem="usuario", confirmada=True)
        m.convencoes.append(c)
        saida.append(c)

    mutar(projeto_id, f)
    return saida[0]


def atualizar_convencao(projeto_id: str, cid: str, campos: dict) -> Convencao:
    def f(m: MapaProjeto) -> None:
        c = next((x for x in m.convencoes if x.id == cid), None)
        if c is None:
            raise arm.NaoEncontrado(f"convenção não encontrada: {cid}")
        if "texto" in campos:
            t = U.sanear(campos["texto"], MAX_CONVENCAO)
            if not t:
                raise arm.ErroEntrada("informe o texto da convenção")
            c.texto, c.origem, c.confirmada = t, "usuario", True
        if "confirmada" in campos:
            c.confirmada = bool(campos["confirmada"])

    m = mutar(projeto_id, f)
    return next(x for x in m.convencoes if x.id == cid)


def excluir_convencao(projeto_id: str, cid: str) -> None:
    def f(m: MapaProjeto) -> None:
        c = next((x for x in m.convencoes if x.id == cid), None)
        if c is None:
            raise arm.NaoEncontrado(f"convenção não encontrada: {cid}")
        m.convencoes.remove(c)
        if c.origem != "usuario":
            m.descartados.append(Descartado(tipo="convencao", chave=U.chave(c.texto)))

    mutar(projeto_id, f)
