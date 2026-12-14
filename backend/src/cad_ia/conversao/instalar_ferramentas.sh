#!/usr/bin/env bash
# Instala as rotas DWG⇄DXF em ferramentas/ (fora do git), sem sudo e sem instalar pacotes.
#
#   bash backend/src/cad_ia/conversao/instalar_ferramentas.sh [oda] [libredwg]
#
# Sem argumentos instala só a ODA (rota recomendada; ver docs/fidelidade.md).
# - oda: ODA File Converter (.deb extraído) + plugin Qt "offscreen" (do wheel PyQt6-Qt6, mesma
#   série Qt do ODA) + libOpenGL.so.0 (do .deb libopengl0). Roda sem tela com QT_QPA_PLATFORM=offscreen.
# - libredwg: compila a GNU LibreDWG de fonte (estática, -j4, uns 10 min). Só para comparação.
# O CADCraft CLI já vem em ferramentas/cadcraft (obtido à parte; opcional, o app funciona sem ele).
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/../../../.." && pwd)"
FERR="$RAIZ/ferramentas"
ODA_DEB_URL="https://www.opendesign.com/guestfiles/get?filename=ODAFileConverter_QT6_lnxX64_11dll.deb"
# Qt do ODA 27.11 é 6.9.3; o plugin precisa ser da mesma série 6.9.
QT_WHEEL_URL="https://files.pythonhosted.org/packages/a8/07/21f7dc188e35b46631707f3b40ace5643a0e03a8e1e446854826d08a04ae/pyqt6_qt6-6.9.2-py3-none-manylinux_2_28_x86_64.whl"
LIBREDWG_VERSAO="0.15"

instalar_oda() {
  local d="$FERR/oda"
  mkdir -p "$d/deb" "$d/qtwheel" "$d/libs/deb"
  echo "== ODA File Converter"
  curl -fsSL -A "Mozilla/5.0" -o "$d/deb/oda.deb" "$ODA_DEB_URL"
  rm -rf "$d/pkg" && dpkg-deb -x "$d/deb/oda.deb" "$d/pkg"
  local bin
  bin="$(ls -d "$d"/pkg/usr/bin/ODAFileConverter_*/ | tail -1)"
  echo "   $(basename "$bin") ($(strings "$bin/lib/libQt6Core.so.6" | grep -m1 -E '^6\.[0-9]+\.[0-9]+$' || echo 'Qt ?'))"

  echo "== plugin Qt offscreen"
  curl -fsSL -o "$d/qtwheel/qt.whl" "$QT_WHEEL_URL"
  (cd "$d/qtwheel" && unzip -o -q qt.whl 'PyQt6/Qt6/plugins/platforms/libqoffscreen.so' 'PyQt6/Qt6/plugins/platforms/libqminimal.so')
  cp "$d"/qtwheel/PyQt6/Qt6/plugins/platforms/*.so "$bin/plugins/platforms/"

  echo "== libOpenGL.so.0"
  (cd "$d/libs/deb" && apt-get download libopengl0 >/dev/null)
  rm -rf "$d/libs/x" && dpkg-deb -x "$d"/libs/deb/libopengl0_*.deb "$d/libs/x"
  cp -a "$d"/libs/x/usr/lib/x86_64-linux-gnu/libOpenGL.so.0* "$d/libs/"

  echo "== teste"
  local faltando
  faltando="$(LD_LIBRARY_PATH="$d/libs" ldd "$bin/ODAFileConverter" | grep 'not found' || true)"
  if [ -n "$faltando" ]; then echo "bibliotecas faltando:"; echo "$faltando"; exit 1; fi
  echo "   ok: $bin/ODAFileConverter"
}

instalar_libredwg() {
  local d="$FERR/libredwg"
  mkdir -p "$d/src"
  echo "== LibreDWG $LIBREDWG_VERSAO (compilando, -j4)"
  (cd "$d/src" && curl -fsSLO "https://ftp.gnu.org/gnu/libredwg/libredwg-$LIBREDWG_VERSAO.tar.xz" \
     && tar xf "libredwg-$LIBREDWG_VERSAO.tar.xz")
  (cd "$d/src/libredwg-$LIBREDWG_VERSAO" \
     && ./configure --prefix="$d/inst" --disable-bindings --disable-python --disable-docs \
          --disable-shared --enable-static >../configure.log 2>&1 \
     && nice -n 10 make -j4 >../make.log 2>&1 && make install >../install.log 2>&1)
  "$d/inst/bin/dwg2dxf" --version
}

alvos=("$@")
[ ${#alvos[@]} -eq 0 ] && alvos=(oda)
for alvo in "${alvos[@]}"; do
  case "$alvo" in
    oda) instalar_oda ;;
    libredwg) instalar_libredwg ;;
    *) echo "alvo desconhecido: $alvo (use oda, libredwg)"; exit 2 ;;
  esac
done
