import os
import re
import shutil
import asyncio
import tempfile
import subprocess
import streamlit as st
import edge_tts
from pydub import AudioSegment

st.set_page_config(page_title="Gerador de Vídeos por Cenas", page_icon="🎬", layout="centered")

st.title("🎬 Gerador de Vídeos por Cenas")
st.caption("Envie o roteiro numerado + imagens das cenas para gerar o vídeo com narração e legendas.")

# --- Configurações na barra lateral ---
with st.sidebar:
    st.header("⚙️ Configurações")
    voz = st.selectbox(
        "Voz da narração",
        ["pt-BR-AntonioNeural", "pt-BR-FranciscaNeural"],
        index=0,
    )
    velocidade = st.select_slider(
        "Velocidade da fala",
        options=["+0%", "+10%", "+15%", "+18%", "+22%", "+25%"],
        value="+18%",
    )
    formato = st.radio(
        "Formato do vídeo",
        ["Vertical 9:16 (Reels / Facebook)", "Horizontal 16:9 (YouTube / Feed)"],
        index=0,
    )
    usar_legendas = st.checkbox("Embutir legendas no vídeo", value=True)
    tamanho_fonte = st.slider("Tamanho da legenda", min_value=14, max_value=30, value=20)
    altura_legenda = st.slider("Altura da legenda (MarginV)", min_value=40, max_value=260, value=120)

LARGURA, ALTURA = (1080, 1920) if "9:16" in formato else (1920, 1080)
FPS = 30
PAUSA_ENTRE_CENAS_MS = 180

# --- Funções auxiliares ---
def parsear_cenas(texto: str):
    padrao = re.compile(r"(?is)cena\s*(\d+)\s*:\s*(.*?)(?=(?:\ncena\s*\d+\s*:)|\Z)")
    encontrados = padrao.findall(texto.strip())
    mapa = {}
    for num_str, fala in encontrados:
        fala_limpa = " ".join(fala.strip().split())
        if fala_limpa:
            mapa[int(num_str)] = fala_limpa
    return sorted(mapa.items(), key=lambda x: x[0])

def mapear_imagens_por_numero(arquivos_enviados):
    # Mapeia número extraído do nome do arquivo (ex: 1.jpg, cena_2.png -> {1: file, 2: file})
    mapa_num = {}
    sem_numero = []
    for arq in arquivos_enviados:
        nome_base = os.path.splitext(arq.name)[0]
        nums = [int(n) for n in re.findall(r"\d+", nome_base)]
        if nums:
            # Usa o primeiro número encontrado no nome do arquivo
            num = nums[0]
            if num not in mapa_num:
                mapa_num[num] = arq
        else:
            sem_numero.append(arq)
    return mapa_num, sem_numero

def formatar_tempo_srt(segundos: float) -> str:
    ms_totais = max(int(round(segundos * 1000)), 0)
    horas = ms_totais // 3_600_000
    resto = ms_totais % 3_600_000
    minutos = resto // 60_000
    resto = resto % 60_000
    segs = resto // 1000
    ms = resto % 1000
    return f"{horas:02d}:{minutos:02d}:{segs:02d},{ms:03d}"

def quebrar_linhas_legenda(texto: str, max_chars: int = 32):
    palavras = texto.split()
    blocos = []
    linha_atual = ""
    for p in palavras:
        teste = f"{linha_atual} {p}".strip()
        if len(teste) <= max_chars:
            linha_atual = teste
        else:
            if linha_atual:
                blocos.append(linha_atual)
            linha_atual = p
    if linha_atual:
        blocos.append(linha_atual)

    agrupados = []
    for i in range(0, len(blocos), 2):
        agrupados.append("\n".join(blocos[i : i + 2]))
    return agrupados

async def gerar_audio_cena(texto: str, caminho_mp3: str, voz_escolhida: str, rate_escolhido: str):
    com = edge_tts.Communicate(text=texto, voice=voz_escolhida, rate=rate_escolhido)
    await com.save(caminho_mp3)

def rodar_async(coro):
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            import nest_asyncio
            nest_asyncio.apply()
            return loop.run_until_complete(coro)
    except RuntimeError:
        pass
    return asyncio.run(coro)

# --- Área 1: Entrada do Roteiro ---
st.subheader("1️⃣ Roteiro por Cenas")
aba_colar, aba_arquivo = st.tabs(["✍️ Colar Roteiro", "📄 Enviar arquivo .txt"])

ROTEIRO_EXEMPLO = """Cena 1: Quando um carro de Fórmula 1 bate, os pilotos que vêm atrás precisam ser avisados na hora.
Cena 2: O aviso chega ao cockpit com luzes amarelas e um sinal sonoro direto no ouvido do piloto.
Cena 3: Painéis luminosos ao redor do circuito dividem a pista e alertam todo o pelotão."""

with aba_colar:
    roteiro_digitado = st.text_area(
        "Escreva ou cole o roteiro no formato 'Cena 1: texto...'",
        value=ROTEIRO_EXEMPLO,
        height=180,
    )

with aba_arquivo:
    arquivo_roteiro = st.file_uploader("Ou envie um arquivo .txt com o roteiro", type=["txt"])

texto_roteiro_final = roteiro_digitado
if arquivo_roteiro is not None:
    texto_roteiro_final = arquivo_roteiro.read().decode("utf-8", errors="ignore")
    st.success(f"Arquivo '{arquivo_roteiro.name}' carregado!")

# --- Área 2: Upload das Imagens ---
st.subheader("2️⃣ Upload das Imagens")
st.info("Dica: nomeie as imagens com o número da cena (ex.: `1.jpg`, `2.png`, `cena_3.jpg`).")
imagens_enviadas = st.file_uploader(
    "Selecione todas as imagens das cenas",
    type=["jpg", "jpeg", "png", "webp"],
    accept_multiple_files=True,
)

# --- Pré-validação visual ---
cenas_parseadas = parsear_cenas(texto_roteiro_final)
if cenas_parseadas:
    st.write(f"**Cenas identificadas no roteiro:** {len(cenas_parseadas)}")

# --- Botão principal de geração ---
if st.button("🚀 Gerar Vídeo Completo", type="primary", use_container_width=True):
    if not shutil.which("ffmpeg"):
        st.error("FFmpeg não encontrado no sistema. Verifique o arquivo packages.txt ou a instalação.")
        st.stop()

    if not cenas_parseadas:
        st.error("Nenhuma cena válida encontrada. Use o padrão 'Cena 1: texto...'.")
        st.stop()

    if not imagens_enviadas:
        st.error("Envie pelo menos uma imagem antes de gerar o vídeo.")
        st.stop()

    mapa_imgs, _ = mapear_imagens_por_numero(imagens_enviadas)
    faltando = [num for num, _ in cenas_parseadas if num not in mapa_imgs]
    if faltando:
        st.error(
            f"Faltam imagens para as cenas: {', '.join(map(str, faltando))}. "
            "Verifique se os arquivos têm o número da cena no nome (ex.: 1.jpg, 2.jpg)."
        )
        st.stop()

    barra = st.progress(0, text="Iniciando montagem...")
    status_box = st.empty()

    with tempfile.TemporaryDirectory() as tmpdir:
        clipes = []
        entradas_srt = []
        tempo_acumulado = 0.0
        pausa_seg = PAUSA_ENTRE_CENAS_MS / 1000.0
        contador_srt = 1
        total_cenas = len(cenas_parseadas)

        for idx_loop, (num_cena, fala) in enumerate(cenas_parseadas, start=1):
            status_box.info(f"Processando Cena {num_cena} ({idx_loop}/{total_cenas})...")
            arq_img = mapa_imgs[num_cena]
            ext_img = os.path.splitext(arq_img.name)[1] or ".jpg"
            caminho_img = os.path.join(tmpdir, f"img_{num_cena}{ext_img}")
            with open(caminho_img, "wb") as f:
                f.write(arq_img.getbuffer())

            mp3_path = os.path.join(tmpdir, f"cena_{num_cena}.mp3")
            wav_path = os.path.join(tmpdir, f"cena_{num_cena}.wav")
            mp4_path = os.path.join(tmpdir, f"cena_{num_cena}.mp4")

            rodar_async(gerar_audio_cena(fala, mp3_path, voz, velocidade))
            audio_seg = AudioSegment.from_mp3(mp3_path)
            audio_seg.export(wav_path, format="wav")

            dur = max(len(audio_seg) / 1000.0, 0.5)
            frames_totais = max(int(dur * FPS), 1)

            # Sincroniza legendas da cena
            blocos_leg = quebrar_linhas_legenda(fala, max_chars=32 if LARGURA < ALTURA else 48)
            total_chars = sum(len(b.replace("\n", " ")) for b in blocos_leg) or 1
            cursor_cena = tempo_acumulado

            for b in blocos_leg:
                chars_b = len(b.replace("\n", " "))
                dur_bloco = dur * (chars_b / total_chars)
                inicio_b = cursor_cena
                fim_b = min(cursor_cena + dur_bloco, tempo_acumulado + dur)
                entradas_srt.append((contador_srt, inicio_b, fim_b, b))
                contador_srt += 1
                cursor_cena = fim_b

            vf = (
                f"scale={LARGURA}:{ALTURA}:force_original_aspect_ratio=increase,"
                f"crop={LARGURA}:{ALTURA},"
                f"zoompan=z='min(zoom+0.0007,1.10)':d={frames_totais}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={LARGURA}x{ALTURA}:fps={FPS},"
                f"format=yuv420p"
            )

            cmd_cena = [
                "ffmpeg", "-y",
                "-loop", "1", "-i", caminho_img,
                "-i", wav_path,
                "-vf", vf,
                "-t", f"{dur:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-b:a", "192k",
                mp4_path,
            ]
            subprocess.run(cmd_cena, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            clipes.append(mp4_path)

            tempo_acumulado += dur + pausa_seg
            barra.progress(int((idx_loop / total_cenas) * 80), text=f"Cena {num_cena} concluída...")

        status_box.info("Unindo cenas e finalizando o vídeo...")
        lista_txt = os.path.join(tmpdir, "lista.txt")
        with open(lista_txt, "w", encoding="utf-8") as f:
            for c in clipes:
                f.write(f"file '{c}'\n")

        video_bruto = os.path.join(tmpdir, "video_bruto.mp4")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", lista_txt, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", video_bruto],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )

        video_saida = os.path.join(tmpdir, "video_final.mp4")
        if usar_legendas:
            srt_path = os.path.join(tmpdir, "legendas.srt")
            with open(srt_path, "w", encoding="utf-8") as f:
                for num_leg, ini, fim, txt in entradas_srt:
                    f.write(f"{num_leg}\n")
                    f.write(f"{formatar_tempo_srt(ini)} --> {formatar_tempo_srt(fim)}\n")
                    f.write(f"{txt}\n\n")

            estilo = (
                f"FontName=DejaVu Sans,FontSize={tamanho_fonte},PrimaryColour=&H00FFFFFF,"
                f"OutlineColour=&H00000000,BackColour=&H80000000,"
                f"BorderStyle=4,Outline=2,Shadow=0,MarginV={altura_legenda},Alignment=2"
            )
            # Escapa caminho do srt para o filtro subtitles do ffmpeg
            srt_escaped = srt_path.replace("\\", "/").replace(":", "\\:")
            subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-i", video_bruto,
                    "-vf", f"subtitles='{srt_escaped}':force_style='{estilo}'",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "22",
                    "-c:a", "copy",
                    video_saida,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
        else:
            shutil.copy(video_bruto, video_saida)

        with open(video_saida, "rb") as f:
            st.session_state["video_pronto_bytes"] = f.read()

        barra.progress(100, text="Vídeo gerado com sucesso!")
        status_box.success("Pronto! Assista abaixo ou clique no botão para baixar.")

# --- Preview e Botão de Download persistente ---
if "video_pronto_bytes" in st.session_state:
    st.video(st.session_state["video_pronto_bytes"])
    st.download_button(
        label="⬇️ Baixar Vídeo MP4",
        data=st.session_state["video_pronto_bytes"],
        file_name="video_cenas_pronto.mp4",
        mime="video/mp4",
        use_container_width=True,
    )
