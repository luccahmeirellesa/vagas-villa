"""Só AVISA: verifica horários no site da INTI, sem login e sem reservar."""
import json, re, time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

# ===== EDITE AQUI: data "2027-01-09" ou dia da semana =====
PREFERENCIAS = [
    {"dia": "sabado", "horarios": ["09:00", "10:00"]},
    {"dia": "domingo", "horarios": ["14:00", "15:00", "16:00"]},
]
SEMANAS = 4

# ===== Se o layout mudar, ajuste os seletores =====
ITEM_DATA = '[data-date], button, a, [role="button"], [role="gridcell"], [role="option"]'
ITEM_HORA = ('button, [role="button"], [role="radio"], [role="option"], label, '
             '[class*="session" i], [class*="hour" i], [class*="horario" i]')

URL = "https://reservaparques.byinti.com/#/event/agendamento-campos-de-futebol-2027"
DIAS = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]
AGORA = datetime.now(ZoneInfo("America/Sao_Paulo"))


def alvos():
    hoje, saida = AGORA.date(), {}
    for p in PREFERENCIAS:
        if p["dia"] in DIAS:
            datas = [hoje + timedelta(i) for i in range(SEMANAS * 7)
                     if (hoje + timedelta(i)).weekday() == DIAS.index(p["dia"])]
        else:
            datas = [date.fromisoformat(p["dia"])]
        for d in datas:
            horas = [h for h in p["horarios"] if d > hoje or h > f"{AGORA:%H:%M}"]
            if d >= hoje and horas:
                saida.setdefault(d, set()).update(horas)
    return sorted(saida.items())


def re_data(d):
    m = MESES[d.month - 1]
    return re.compile(rf"{d.isoformat()}|(?<!\d)0?{d.day}/0?{d.month}(?!\d)(?!/(?!{d.year}))"
                      rf"|(?<!\d)0?{d.day}\s*(de\s+)?({m}|{m[:3]})", re.I)


def re_hora(hora):
    h, m = hora.split(":")
    fim = rf"(:{m}|h{m})" if m != "00" else r"(:00|h00|h(?!\d))"
    return re.compile(rf"(?<!\d)(?<!às )(?<!as )(?<!até )(?<![-–] )(?<![-–])0?{int(h)}{fim}(?!\d)", re.I)


def procurar(page, seletor, regex, segundos=8):
    """Retorna (elemento disponível ou None, se o item existe na tela)."""
    limite, existe = time.monotonic() + segundos, False
    while True:
        for el in page.locator(seletor).all():
            try:
                if not el.is_visible():
                    continue
                texto = " ".join([el.inner_text(timeout=1000)] + [
                    el.get_attribute(a, timeout=1000) or "" for a in ("aria-label", "data-date")])
                if len(texto) > 150 or not regex.search(texto):
                    continue
                existe = True
                classe = el.get_attribute("class", timeout=1000) or ""
                if (el.is_enabled() and "disabled" not in classe
                        and el.get_attribute("aria-disabled", timeout=1000) != "true"
                        and not re.search("esgotad|indispon|lotad|encerrad", texto, re.I)):
                    return el, True
            except Exception:
                continue
        if existe or time.monotonic() > limite:
            return None, existe
        page.wait_for_timeout(400)


def verificar(page):
    vagas = []
    for d, horas in alvos():
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.reload()
        page.wait_for_timeout(5000)
        qualquer = re.compile(r"\d{1,2}/\d{1,2}|\d{4}-\d\d-\d\d|\d\s*(de\s+)?(" + "|".join(MESES) + ")", re.I)
        if not procurar(page, ITEM_DATA, qualquer, 60)[1]:
            print("TEXTO DA TELA:", page.inner_text("body")[:1500])
            raise RuntimeError("Não reconheci datas na página. Ajuste ITEM_DATA.")
        botao, _ = procurar(page, ITEM_DATA, re_data(d), 4)
        if not botao:
            continue
        botao.click()
        page.wait_for_timeout(3000)
        if not procurar(page, ITEM_HORA, re.compile(r"\d(:\d\d|h)"), 10)[1]:
            raise RuntimeError("Não reconheci horários. Ajuste ITEM_HORA.")
        vagas += [{"data": d.isoformat(), "horario": h} for h in sorted(horas)
                  if procurar(page, ITEM_HORA, re_hora(h), 1)[0]]
    return vagas


def main():
    arq = Path("vagas.json")
    antes = json.loads(arq.read_text()) if arq.exists() else {"vagas": []}
    saida = {"verificado": AGORA.isoformat(timespec="seconds"), "erro": None, "vagas": antes["vagas"]}
    try:
        with sync_playwright() as p:
            page = p.chromium.launch().new_page(locale="pt-BR", timezone_id="America/Sao_Paulo",
                user_agent=("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/140.0.0.0 Safari/537.36 "
                            "VagasVilla/1.0 (+https://github.com/luccahmeirellesa/vagas-villa)"))
            # Diagnóstico: mostra no log o que o site não conseguiu carregar.
            page.on("response", lambda r: r.status >= 400 and print("HTTP", r.status, r.url.split("?")[0]))
            page.on("requestfailed", lambda r: print("FALHOU", r.url.split("?")[0], r.failure))
            page.on("pageerror", lambda e: print("ERRO DA PÁGINA:", e))
            # Esconde o aviso de cookies (sem aceitar), para não bloquear cliques.
            page.add_init_script("""addEventListener('DOMContentLoaded', () => {
                const s = document.createElement('style');
                s.textContent = '#onetrust-consent-sdk{display:none!important}';
                document.head.appendChild(s); });""")
            try:
                saida["vagas"] = verificar(page)
            except Exception:
                page.screenshot(path="erro_debug.png", full_page=True)
                raise
        novas = [v for v in saida["vagas"] if v not in antes["vagas"]]
        if novas:
            linhas = "\n".join(f"- {date.fromisoformat(v['data']):%d/%m/%Y} às {v['horario']}" for v in novas)
            Path("novas.md").write_text(f"Horários que apareceram:\n\n{linhas}\n\n[Reservar]({URL})\n")
    except Exception as e:
        saida["erro"] = str(e).splitlines()[0]
        raise
    finally:
        arq.write_text(json.dumps(saida, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
