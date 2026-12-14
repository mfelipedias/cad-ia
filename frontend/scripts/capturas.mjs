// Capturas de tela da interface no modo mock (celular 390×844 e tablet 1340×800).
// Uso: npm run dev:mock (noutro terminal) e depois
//   PLAYWRIGHT_CORE=/caminho/para/node_modules/playwright-core node scripts/capturas.mjs
// Não baixa navegador: usa o Chromium que o playwright-core indicado já encontra no cache.
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const URL_BASE = process.env.URL_BASE || "http://127.0.0.1:18311/";
const SAIDA = process.env.SAIDA || new globalThis.URL("../capturas/", import.meta.url).pathname;
mkdirSync(SAIDA, { recursive: true });

const navegador = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });

async function esperarPlanta(pg) {
  await pg.waitForSelector(".planta canvas", { timeout: 20000 });
  await pg.waitForFunction(() => !document.querySelector(".carga-planta"), null, { timeout: 30000 });
  await pg.waitForTimeout(400);
}

// Proposta pendente de uma execução anterior (o mock guarda estado enquanto o Vite roda): rejeita.
async function limparPendente(pg) {
  await pg.waitForTimeout(800);
  if (await pg.locator(".barra-proposta .aceitar").count()) {
    await pg.click(".barra-proposta button:has-text('Rejeitar')");
    await pg.waitForFunction(() => !document.querySelector(".barra-proposta"));
  }
}

async function caixaPlanta(pg) {
  return pg.locator(".planta").boundingBox();
}

async function arrastar(pg, pontos) {
  await pg.mouse.move(pontos[0][0], pontos[0][1]);
  await pg.mouse.down();
  for (const [x, y] of pontos.slice(1)) await pg.mouse.move(x, y, { steps: 4 });
  await pg.mouse.up();
}

async function marcar(pg, b, escala = 1) {
  const X = (f) => b.x + b.width * f, Y = (f) => b.y + b.height * f;
  await pg.click('button[aria-label="Retângulo"]');
  await arrastar(pg, [[X(0.18), Y(0.55)], [X(0.18 + 0.14 * escala), Y(0.72)]]);
  await pg.click('button[aria-label="Seta"]');
  await arrastar(pg, [[X(0.55), Y(0.35)], [X(0.62), Y(0.5)]]);
  await pg.click('button[aria-label="Nuvem de revisão"]');
  const nuvem = [];
  for (let i = 0; i <= 24; i++) {
    const t = (i / 24) * Math.PI * 2;
    nuvem.push([X(0.7) + Math.cos(t) * 50 * escala, Y(0.3) + Math.sin(t) * 32 * escala]);
  }
  await arrastar(pg, nuvem);
  await pg.click('button[aria-label="Caneta livre"]');
  const livre = [];
  for (let i = 0; i <= 20; i++) livre.push([X(0.35) + i * 6 * escala, Y(0.25) + Math.sin(i / 3) * 14]);
  await arrastar(pg, livre);
}

async function sessao(nome, viewport, opcoes = {}) {
  const ctx = await navegador.newContext({ viewport, deviceScaleFactor: 2, ...opcoes });
  const pg = await ctx.newPage();
  pg.on("pageerror", (e) => console.error(`[${nome}] erro na página:`, e.message));
  pg.on("console", (m) => { if (m.type() === "error") console.error(`[${nome}] console:`, m.text()); });
  return { ctx, pg };
}

// ------------------------------------------------------------------ tablet
{
  const { ctx, pg } = await sessao("tablet", { width: 1340, height: 800 });
  await pg.goto(URL_BASE);
  await pg.waitForSelector(".linha-projeto");
  await pg.screenshot({ path: `${SAIDA}tablet-1-projetos.png` });
  await pg.goto(`${URL_BASE}#/p/a1b2c3d4e5f6`);
  await esperarPlanta(pg);
  await limparPendente(pg);
  await pg.screenshot({ path: `${SAIDA}tablet-2-planta.png` });
  const b = await caixaPlanta(pg);
  await marcar(pg, b);
  await pg.screenshot({ path: `${SAIDA}tablet-3-marcacoes.png` });
  await pg.fill(".composer textarea", "Troca essas tomadas pro circuito 5 e passa o eletroduto por aqui");
  await pg.click(".botao-enviar");
  await pg.waitForTimeout(1500);
  await pg.screenshot({ path: `${SAIDA}tablet-4-andamento.png` });
  await pg.waitForSelector(".barra-proposta", { timeout: 15000 });
  await pg.waitForTimeout(600);
  await pg.screenshot({ path: `${SAIDA}tablet-5-proposta.png` });
  await pg.click(".barra-proposta .aceitar");
  await pg.waitForFunction(() => !document.querySelector(".barra-proposta"), null, { timeout: 15000 });
  await esperarPlanta(pg);
  await pg.screenshot({ path: `${SAIDA}tablet-6-aceita.png` });
  await pg.click('button[title="Tema escuro"]');
  await pg.click('button[title="Camadas"]');
  await pg.waitForTimeout(400);
  await pg.screenshot({ path: `${SAIDA}tablet-7-escuro-camadas.png` });
  await ctx.close();
}

// ------------------------------------------------------------------ celular
{
  const { ctx, pg } = await sessao("celular", { width: 390, height: 844 }, { isMobile: true, hasTouch: true });
  await pg.goto(URL_BASE);
  await pg.waitForSelector(".linha-projeto");
  await pg.screenshot({ path: `${SAIDA}celular-1-projetos.png` });
  await pg.goto(`${URL_BASE}#/p/a1b2c3d4e5f6`);
  await esperarPlanta(pg);
  await limparPendente(pg);
  await pg.screenshot({ path: `${SAIDA}celular-2-planta.png` });
  const b = await caixaPlanta(pg);
  await marcar(pg, { ...b, height: b.height * 0.8 }, 0.7);
  await pg.screenshot({ path: `${SAIDA}celular-3-marcacoes.png` });
  await pg.click(".folha-alca");
  await pg.waitForTimeout(400);
  await pg.fill(".composer textarea", "Troca essas tomadas pro circuito 5");
  await pg.screenshot({ path: `${SAIDA}celular-4-folha.png` });
  await pg.click(".botao-enviar");
  await pg.waitForSelector(".barra-proposta", { timeout: 15000 });
  await pg.waitForTimeout(600);
  await pg.screenshot({ path: `${SAIDA}celular-5-proposta.png` });
  await ctx.close();
}

await navegador.close();
console.log("capturas em", SAIDA);
