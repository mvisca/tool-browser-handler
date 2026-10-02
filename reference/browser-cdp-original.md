# Replicar en otra máquina: `browser-cdp` y `leeme`

Documento de traspaso para otro modelo/agente. Dos capacidades independientes,
verificadas en Ubuntu 25.x + Wayland, septiembre 2026. Cada sección es
autónoma: se puede instalar una sin la otra.

Lo marcado **[VERIFICAR]** depende de la máquina destino y hay que comprobarlo,
no asumirlo.

---

# Parte 1 — `leeme`: text-to-speech local con Piper

## Qué es

Un comando de shell que lee texto en voz alta por los altavoces. Sin red, sin
API, sin daemon residente: cada invocación carga el modelo, sintetiza y sale.

**Dos piezas separadas, no confundirlas:**

| pieza | qué es |
|---|---|
| `piper` | Programa Python (GPL-3.0-or-later). Orquesta: fonemiza el texto, invoca el motor, emite PCM |
| `onnxruntime` 1.30.0 | Motor de inferencia. Ejecuta la red neuronal |
| `*.onnx` | El modelo: datos pasivos, ~61 MB de pesos + grafo. No ejecuta nada por sí mismo |

Pipeline completo:

```
texto → [espeak-ng como fonemizador] → fonemas → [red neuronal] → audio PCM → aplay
```

espeak-ng sobrevive en el pipeline **solo como fonemizador** (texto → símbolos
IPA). El sintetizador de formantes de espeak queda sustituido por la red
neuronal — ahí está la diferencia audible frente a `spd-say`/`espeak` a secas.
espeak-ng va embebido como **librería** (`espeakbridge`), no hace falta el
binario en PATH.

## Requisitos

```bash
# 1. uv (gestor de paquetes Python). Si no está:
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. aplay (reproductor ALSA). [VERIFICAR]
command -v aplay || sudo apt install -y alsa-utils
```

**[VERIFICAR] audio:** funciona sobre ALSA directo, y también bajo PipeWire o
PulseAudio (ambos exponen capa de compatibilidad ALSA). Comprobar que hay
tarjeta de salida:

```bash
aplay -l    # debe listar al menos una tarjeta
```

Nota: en la máquina de origen `pactl` NO está instalado y funciona igual —
`aplay` no lo necesita.

## Instalación

```bash
# 1. Piper como herramienta aislada
uv tool install piper-tts

# 2. Descargar una voz. OJO: el subcomando --download-dir del CLI principal
#    falla en silencio (deja el directorio vacío). Usar el módulo dedicado:
mkdir -p ~/.local/share/piper-voices
cd ~/.local/share/piper-voices
uv tool run --from piper-tts python -m piper.download_voices es_MX-claude-high

# 3. Verificar que bajó el par de ficheros
ls -la ~/.local/share/piper-voices/
#   es_MX-claude-high.onnx        ~61 MB   (pesos)
#   es_MX-claude-high.onnx.json   ~5 KB    (metadatos: sample rate, fonemas, escalas)
```

### Procedencia de las voces

No son de Anthropic ni de Claude — el nombre `claude` es el **dataset** del
hablante. Vienen del repo comunitario de Rhasspy en HuggingFace. La URL está
hardcodeada en `piper/download_voices.py`:

```
https://huggingface.co/rhasspy/piper-voices/resolve/main/{familia}/{lang}/{voz}/{calidad}/...
```

Alternativas en castellano si `es_MX-claude-high` no convence (acento mexicano):

| voz | calidad | sample rate |
|---|---|---|
| `es_ES-davefx-medium` | medium | 22050 Hz |
| `es_ES-sharvard-medium` | medium | 22050 Hz (2 hablantes) |
| `es_ES-carlfm-x_low` | x_low | 16000 Hz |

**Importante:** si se cambia de voz, ajustar `-r 22050` en el `aplay` del
wrapper al sample rate que declare el `.onnx.json` de esa voz. Un x_low a
16000 Hz reproducido a 22050 suena acelerado y agudo.

## El wrapper

```bash
cat > ~/.local/bin/leeme <<'EOF'
#!/bin/bash
# TTS local con Piper (neural). Uso:
#   leeme "texto"              |  echo "texto" | leeme
#   leeme -r "texto"           rápido   (length_scale 0.82)
#   leeme -l "texto"           lento    (length_scale 1.15)
#   leeme -s 0.7 "texto"       escala explícita (menor = más rápido)
#   leeme -v <voz> "texto"     otra voz
set -euo pipefail
VOICES_DIR="$HOME/.local/share/piper-voices"
VOZ="${VOZ:-es_MX-claude-high}"
SCALE="${SCALE:-1.0}"
while [ $# -gt 0 ]; do
  case "$1" in
    -v) VOZ="$2"; shift 2 ;;
    -r) SCALE="0.82"; shift ;;
    -l) SCALE="1.15"; shift ;;
    -s) SCALE="$2"; shift 2 ;;
    --) shift; break ;;
    *) break ;;
  esac
done
MODEL="$VOICES_DIR/$VOZ.onnx"
if [ ! -f "$MODEL" ]; then
  echo "Voz '$VOZ' no encontrada. Disponibles:" >&2
  ls -1 "$VOICES_DIR"/*.onnx 2>/dev/null | xargs -rn1 basename | sed 's/\.onnx$/  /' >&2
  exit 1
fi
if [ $# -gt 0 ]; then TEXT="$*"; else TEXT="$(cat)"; fi
printf '%s' "$TEXT" | "$HOME/.local/bin/piper" -m "$MODEL" --length-scale "$SCALE" --output-raw 2>/dev/null \
  | aplay -q -r 22050 -f S16_LE -t raw -
EOF
chmod +x ~/.local/bin/leeme

# PATH (si no estaba ya)
grep -q '.local/bin' ~/.bashrc || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
```

## Verificación

```bash
leeme "Prueba de sonido, uno dos tres."
leeme -r "Ahora más rápido."
echo "También funciona por tubería." | leeme
```

Si no se oye nada pero el comando sale con 0: el problema es de audio
(`aplay -l`), no de Piper. Comprobar Piper aislado:

```bash
printf 'prueba' | piper -m ~/.local/share/piper-voices/es_MX-claude-high.onnx -f /tmp/t.wav
ls -la /tmp/t.wav    # debe pesar decenas de KB
```

## Cómo controlar la velocidad (y por qué no hace falta reentrenar)

El modelo recibe tres tensores, uno de ellos es `scales`:

```python
# piper/voice.py
args = {
    "input":         phoneme_ids_array,    # int64 — ids de fonema
    "input_lengths": phoneme_ids_lengths,  # int64
    "scales":        scales,               # float32 [noise_scale, length_scale, noise_w_scale]
}
result = self.session.run(None, args)
```

`length_scale` es **entrada del grafo**, no un peso. Por eso cambiar la
velocidad es pasar otro número, no reentrenar. Menor = más rápido.

## Notas de rendimiento

- La primera invocación es lenta: al crear el `InferenceSession`, onnxruntime
  deserializa el grafo, lo **optimiza** (`ORT_ENABLE_ALL` por defecto: fusión
  de nodos, constant folding, reordenación), elige kernels y preasigna arena de
  memoria. El grafo que se ejecuta no es literalmente el del fichero.
- Como cada `leeme` es un proceso nuevo, ese coste se paga siempre. A cambio no
  queda ningún daemon comiendo RAM.
- **[VERIFICAR] GPU:** en la máquina de origen no hay CUDA, los providers son
  `['AzureExecutionProvider', 'CPUExecutionProvider']`. En CPU va de sobra para
  frases; para textos largos conviene trocear.

---

# Parte 2 — `browser-cdp`: automatizar Brave vía CDP

## Qué es

Control del navegador (navegar, clicar, rellenar, leer DOM, red, consola,
screenshots) desde el agente, vía Chrome DevTools Protocol. La ventana se abre
**visible en la pantalla del usuario y con su perfil real**, así que hereda sus
sesiones iniciadas.

## Cuál es el servidor MCP realmente (no asumir por el nombre)

El alias es `brave-devtools`, pero el paquete que ejecuta es el oficial de
Google/Puppeteer **`chrome-devtools-mcp`**. No existe ningún paquete llamado
"brave-devtools-mcp" en uso aquí (hay uno homónimo abandonado en npm — no
confundir).

`~/.claude/settings.json`:

```json
{
  "mcpServers": {
    "brave-devtools": {
      "command": "npx",
      "args": ["-y", "chrome-devtools-mcp@latest", "--browserUrl", "http://127.0.0.1:9222"]
    }
  },
  "allowedMcpServers": ["brave-devtools"]
}
```

## Nombrado de las tools — causa nº 1 de fallo

Claude Code expone tools MCP como `mcp__<servidor>__<tool>`, con prefijo
`mcp__` y **doble** guion bajo:

```
✅ mcp__brave-devtools__navigate_page
❌ brave-devtools_navigate_page
```

Un agente que use el segundo formato reportará "las tools no existen" aunque
todo esté bien configurado y el navegador corriendo.

## Lanzador

```bash
# (sin directorio previo: el log va a /tmp)
cat > ~/.local/bin/brave-debug <<'EOF'
#!/bin/bash
# Lanza Brave con remote debugging para MCP.
# NOTA 1: no usar `pkill -f brave` — con -f compara la línea completa de
#         comandos y mata el propio comando que lo invoca.
# NOTA 2: no usar `pkill brave` a secas — este script se llama "brave-debug"
#         y se mataría a sí mismo. -x = match EXACTO del nombre.
pkill -x brave 2>/dev/null
sleep 1

BRAVE_BIN="/snap/bin/brave"

# NO pasar --user-data-dir: el snap es estricto (AppArmor deniega dirs ocultos
# en ~/.config) y remapea $HOME a ~/snap/brave/<rev>/. Sin override usa el
# perfil nativo → ventana visible + sesiones del usuario.
# setsid: desacopla del process-group para sobrevivir al cierre del shell.
setsid nohup "$BRAVE_BIN" \
  --remote-debugging-port=9222 \
  > /tmp/brave-debug.log 2>&1 < /dev/null &

echo "Brave launched with remote debugging on port 9222 (pid $!)"
EOF
chmod +x ~/.local/bin/brave-debug
```

**[VERIFICAR] ruta del binario.** `/snap/bin/brave` es específico de instalación
snap. En la máquina destino comprobar:

```bash
command -v brave-browser || command -v brave || ls /snap/bin/brave
```

Con instalación `.deb` el binario es `brave-browser` y **sí** se puede pasar
`--user-data-dir` (la restricción de AppArmor es del snap). Ajustar el script
en consecuencia.

## Uso

```bash
brave-debug
sleep 8                                        # el arranque tarda; no acortar
curl -s http://127.0.0.1:9222/json/version     # debe devolver JSON
```

Luego las tools `mcp__brave-devtools__*`.

**La conexión CDP es lazy**: `chrome-devtools-mcp` conecta en el primer tool
call, no al arrancar el servidor MCP. Consecuencia práctica: **no importa el
orden** entre lanzar Brave y abrir la sesión del agente. Si las tools no
aparecen en la lista de la sesión, el problema es que el cliente no instanció
ese servidor MCP — no que Brave no estuviera arriba. Diagnóstico: `/mcp` en
Claude Code.

## Tools principales

| Tool | Para qué |
|---|---|
| `list_pages` / `select_page` / `new_page` / `close_page` | Gestión de pestañas |
| `navigate_page` | URL / reload / back / forward |
| `take_snapshot` | Árbol de accesibilidad con `uid`s — **preferir sobre screenshot** |
| `take_screenshot` | Captura visual |
| `click` / `fill` / `fill_form` / `hover` / `drag` | Interacción (requieren `uid` del snapshot) |
| `press_key` / `type_text` | Teclado |
| `evaluate_script` | JS en la página; devuelve JSON serializable |
| `list_network_requests` / `get_network_request` | Red |
| `list_console_messages` | Consola |
| `wait_for` | Esperar texto en la página |
| `emulate` / `resize_page` | Viewport, throttling, geolocalización |

Flujo normal: `take_snapshot` → coger el `uid` → `click`/`fill` con ese `uid`.
Los `uid` caducan al cambiar el DOM: re-snapshotear tras cada navegación.

## Footguns

| Síntoma | Causa | Arreglo |
|---|---|---|
| `Connection refused` en 9222 | Brave sin el flag, o aún arrancando | `brave-debug`; esperar ~8 s |
| `SingletonLock: Permission denied` | Se pasó `--user-data-dir` con snap | Lanzar SIN ese flag |
| El comando de lanzamiento se cuelga o se autodestruye | `pkill -f brave` / `pkill brave` | `pkill -x brave` |
| El navegador muere al acabar el tool call | Limpieza del process-group del shell | `setsid nohup ... < /dev/null &` |
| Output gigante de `list_network_requests` | Ruido (`chrome-extension://invalid`) | Filtrar por `resourceTypes` |

### Procesos en background desde la tool bash

```bash
comando &                                        # ❌ muere al cerrar el tool call
nohup comando &                                  # ❌ ignora SIGHUP, no el SIGTERM del cleanup
setsid nohup comando > log 2>&1 < /dev/null &    # ✅ sobrevive
```

### Diálogos del navegador — regla dura

**No provocar `alert()`, `confirm()`, `prompt()` ni modales.** Bloquean todos
los eventos del navegador y el agente deja de recibir comandos: la sesión queda
muerta hasta que un humano los descarte a mano. Para depurar usar
`console.log` + `list_console_messages`. Si hay que tocar un botón que puede
abrir confirmación (un "Eliminar"), avisar al usuario antes.

## Apagar

```bash
pkill -x brave    # relanzar normal, sin el flag
```

---

# Resumen de ficheros creados

| Ruta | Qué |
|---|---|
| `~/.local/bin/leeme` | Wrapper TTS |
| `~/.local/bin/brave-debug` | Lanzador de Brave con CDP |
| `~/.local/share/piper-voices/*.onnx{,.json}` | Modelo de voz (~61 MB) |
| `~/.local/share/uv/tools/piper-tts/` | Venv de Piper (uv) |
| `~/.claude/settings.json` | Entrada `mcpServers.brave-devtools` |

Ninguno deja daemon residente. `leeme` no consume nada en reposo; Brave solo
mientras esté abierto.
