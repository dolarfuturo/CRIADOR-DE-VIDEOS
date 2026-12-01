import os
import re
import json
import shutil
import asyncio
import tempfile
import subprocess
import streamlit as st
import edge_tts

st.set_page_config(page_title="Gerador de Vídeos por Cenas", page_icon="🎬", layout="centered")

st.title("🎬 Gerador de Vídeos por Cenas")
st.caption("Envie o roteiro numerado + imagens das cenas para gerar o vídeo com narração e legendas.")

CORES_LETRA = {
    "Branco": "&H00FFFFFF",
    "Amarelo": "&H0000FFFF",
    "Ciano": "&H00FFFF00",
    "Verde": "&H0000FF00",
    "Preto": "&H00000000",
}

CORES_DESTAQUE = {
    "Amarelo": "&H00FFFF&",
    "Ciano": "&HFFFF00&",
    "Verde": "&H00FF00&",
}

CORES_FUNDO = {
    "Preto (forte)": "&H28000000",
    "Preto (médio)": "&H66000000",
    "Preto (leve)": "&H99000000",
    "Azul escuro": "&H38401000",
    "Vinho / Vermelho escuro": "&H38000045",
    "Sem fundo (só contorno)": "&HFF000000",
}

MOVIMENTOS_DISPONIVEIS = ["auto", "zoom_in", "zoom_out", "pan_dir", "pan_esq", "ultrapassagem"]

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
    movimento_padrao = st.selectbox(
        "Movimento padrão das cenas",
        MOVIMENTOS_DISPONIVEIS,
        index=0,
        help="Use [ultrapassagem], [zoom_in], [zoom_out], [pan_dir] ou [pan_esq] no roteiro para definir por cena.",
    )
    usar_legendas = st.checkbox("Embutir legendas no vídeo", value=True)
    estilo_legenda = st.selectbox(
        "Estilo de legenda",
        ["Destaque branco/amarelo", "Cor sólida simples"],
        index=0,
        help="Destaque branco/amarelo mantém a frase estável e acende a palavra falada na cor de destaque.",
    )
    cor_destaque_nome = st.selectbox(
        "Cor da palavra ativa",
        list(CORES_DESTAQUE.keys()),
        index=0,
    )
    palavras_por_bloco = st.slider("Palavras por legenda", min_value=1, max_value=4, value=3)
    cor_letra_nome = st.selectbox("Cor base da letra", list(CORES_LETRA.keys()), index=0)
    cor_fundo_nome = st.selectbox("Cor de fundo da legenda", list(CORES_FUNDO.keys()), index=5)
    tamanho_fonte = st.slider("Tamanho da legenda", min_value=14, max_value=30, value=20)
    altura_legenda = st.slider("Altura da legenda (MarginV)", min_value=30, max_value=260, value=110)
    ajuste_sync_ms = st.slider("Ajuste fino da legenda (ms)", min_value=-350, max_value=350, value=-80, step=10)

LARGURA, ALTURA = (1080, 1920) if "9:16" in formato else (1920, 1080)
FPS = 30


def parsear_cenas(texto: str):
    padrao = re.compile(r"(?is)cena\s*(\d+)(?:\s*\[([^\]]+)\])?\s*:\s*(.*?)(?=(?:\ncena\s*\d+(?:\s*\[[^\]]+\])?\s*:)|\Z)")
    encontrados = padrao.findall(texto.strip())
    mapa = {}
    for num_str, tag_mov, fala in encontrados:
        fala_limpa = " ".join(fala.strip().split())
        mov_limpo = (tag_mov or "").strip().lower()
        if mov_limpo not in MOVIMENTOS_DISPONIVEIS:
            mov_limpo = ""
        if fala_limpa:
            mapa[int(num_str)] = (fala_limpa, mov_limpo)
    return sorted(mapa.items(), key=lambda x: x[0])


def resolver_movimento(mov_cena: str, mov_padrao: str, indice_zero: int) -> str:
    escolha = mov_cena if mov_cena else mov_padrao
    if escolha == "auto":
        ciclo = ["zoom_in", "pan_dir", "zoom_out", "pan_esq"]
        return ciclo[indice_zero % len(ciclo)]
    return escolha


def construir_vf_cena(movimento: str, largura: int, altura: int, frames_totais: int, fps: int) -> str:
    base = f"scale={largura}:{altura}:force_original_aspect_ratio=increase,crop={largura}:{altura},"
    d = max(frames_totais, 1)

    if movimento == "zoom_out":
        zp = (
            f"zoompan=z='if(eq(on,1),1.12,max(zoom-0.0008,1.0))':"
            f"d={d}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={largura}x{altura}:fps={fps}"
        )
    elif movimento == "pan_dir":
        zp = (
            f"zoompan=z='1.08':d={d}:"
            f"x='(iw-iw/zoom)*(on/{max(d-1,1)})':y='ih/2-(ih/zoom/2)':s={largura}x{altura}:fps={fps}"
        )
    elif movimento == "pan_esq":
        zp = (
            f"zoompan=z='1.08':d={d}:"
            f"x='(iw-iw/zoom)*(1-(on/{max(d-1,1)}))':y='ih/2-(ih/zoom/2)':s={largura}x{altura}:fps={fps}"
        )
    elif movimento == "ultrapassagem":
        # Impulso progressivo simulando passagem/ultrapassagem com leve vibração de velocidade
        zp = (
            f"zoompan=z='min(1.03 + 0.14*pow(on/{max(d-1,1)}, 1.6), 1.18)':d={d}:"
            f"x='(iw-iw/zoom)*(0.25 + 0.50*pow(on/{max(d-1,1)}, 1.3)) + 3*sin(on*1.4)':"
            f"y='ih/2-(ih/zoom/2) + 2*cos(on*1.7)':s={largura}x{altura}:fps={fps}"
        )
    else:  # zoom_in
        zp = (
            f"zoompan=z='min(zoom+0.0007,1.10)':"
            f"d={d}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={largura}x{altura}:fps={fps}"
        )

    return f"{base}{zp},format=yuv420p"


def mapear_imagens_por_numero(arquivos_enviados):
    mapa_num = {}
    for arq in arquivos_enviados:
        nome_base = os.path.splitext(arq.name)[0]
        nums = [int(n) for n in re.findall(r"\d+", nome_base)]
        if nums:
            num = nums[0]
            if num not in mapa_num:
                mapa_num[num] = arq
    return mapa_num


def obter_duracao_midia(caminho_arquivo: str) -> float:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "json",
        caminho_arquivo,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    dados = json.loads(res.stdout)
    dur = float(dados["format"]["duration"])
    return max(dur, 0.5)


def formatar_tempo_ass(segundos: float) -> str:
    cs_totais = max(int(round(segundos * 100)), 0)
    h = cs_totais // 360000
    resto = cs_totais % 360000
    m = resto // 6000
    resto = resto % 6000
    s = resto // 100
    cs = resto % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def escapar_ass_texto(texto: str) -> str:
    limpo = " ".join(texto.replace("{", "").replace("}", "").split())
    return limpo


async def gerar_audio_e_tempos(texto: str, caminho_mp3: str, voz_escolhida: str, rate_escolhido: str):
    """Gera o MP3 e captura o tempo real de cada palavra falada."""
    com = edge_tts.Communicate(text=texto, voice=voz_escolhida, rate=rate_escolhido)
    eventos_palavras = []

    with open(caminho_mp3, "wb") as f_mp3:
        async for chunk in com.stream():
            tipo = chunk.get("type")
            if tipo == "audio":
                f_mp3.write(chunk["data"])
            elif tipo == "WordBoundary":
                ini_s = chunk.get("offset", 0) / 10_000_000.0
                dur_s = chunk.get("duration", 0) / 10_000_000.0
                palavra = " ".join((chunk.get("text") or "").strip().split())
                if palavra:
                    eventos_palavras.append((ini_s, ini_s + max(dur_s, 0.06), palavra))

    return eventos_palavras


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


def montar_legendas_da_cena(
    eventos_palavras,
    fala_fallback: str,
    dur_mp3: float,
    dur_clipe_real: float,
    offset_cena: float,
    tamanho_grupo: int,
    ajuste_seg: float,
    modo_destaque: bool = True,
    cor_destaque_ass: str = "&H00FFFF&",
):
    entradas = []
    escala = dur_clipe_real / max(dur_mp3, 0.01)

    if eventos_palavras:
        palavras_ajustadas = []
        for ini_raw, fim_raw, pal in eventos_palavras:
            ini_rel = max(0.0, min((ini_raw * escala) + ajuste_seg, dur_clipe_real))
            fim_rel = max(ini_rel + 0.06, min((fim_raw * escala) + ajuste_seg, dur_clipe_real))
            palavras_ajustadas.append((ini_rel, fim_rel, escapar_ass_texto(pal)))

        for i in range(0, len(palavras_ajustadas), tamanho_grupo):
            grupo = palavras_ajustadas[i : i + tamanho_grupo]
            if not grupo:
                continue

            if not modo_destaque:
                texto_grupo = " ".join(p[2] for p in grupo)
                ini_bloco = grupo[0][0]
                fim_bloco = max(grupo[-1][1], ini_bloco + 0.08)
                entradas.append((offset_cena + ini_bloco, offset_cena + fim_bloco, texto_grupo))
            else:
                # Mantém a frase estável no bloco e acende cada palavra na cor de destaque na hora da fala
                for idx_ativa, (ini_p, fim_p, _) in enumerate(grupo):
                    ini_passo = ini_p
                    if idx_ativa + 1 < len(grupo):
                        fim_passo = max(ini_passo + 0.05, grupo[idx_ativa + 1][0])
                    else:
                        fim_passo = max(fim_p, ini_passo + 0.08)

                    partes_formatadas = []
                    for j, (_, _, pal_j) in enumerate(grupo):
                        if j == idx_ativa:
                            partes_formatadas.append(f"{{\\c{cor_destaque_ass}}}{pal_j}")
                        else:
                            partes_formatadas.append(f"{{\\c&HFFFFFF&}}{pal_j}")

                    linha_ass = " ".join(partes_formatadas)
                    entradas.append((offset_cena + ini_passo, offset_cena + fim_passo, linha_ass))
    else:
        palavras = [escapar_ass_texto(p) for p in fala_fallback.split() if p.strip()]
        pedacos = [" ".join(palavras[i : i + tamanho_grupo]) for i in range(0, len(palavras), tamanho_grupo)]
        total_letras = sum(len(p) for p in pedacos) or 1
        cursor = 0.0
        for ped in pedacos:
            dur_p = dur_clipe_real * (len(ped) / total_letras)
            ini_rel = max(0.0, cursor + ajuste_seg)
            fim_rel = max(ini_rel + 0.08, min(cursor + dur_p + ajuste_seg, dur_clipe_real))
            entradas.append((offset_cena + ini_rel, offset_cena + fim_rel, ped))
            cursor += dur_p

    return entradas


st.subheader("1️⃣ Roteiro por Cenas")
aba_colar, aba_arquivo = st.tabs(["✍️ Colar Roteiro", "📄 Enviar arquivo .txt"])

ROTEIRO_EXEMPLO = """Cena 1 [zoom_in]: Quando um carro de Fórmula 1 bate, os pilotos que vêm atrás precisam ser avisados na hora.
Cena 2 [ultrapassagem]: O aviso chega ao cockpit com luzes amarelas e um sinal sonoro direto no ouvido do piloto.
Cena 3 [pan_dir]: Painéis luminosos ao redor do circuito dividem a pista e alertam todo o pelotão."""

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

st.subheader("2️⃣ Upload das Imagens")
st.info("Nomeie as imagens com o número da cena (ex.: `1.jpg`, `2.png`, `cena_3.jpg`).")
imagens_enviadas = st.file_uploader(
    "Selecione todas as imagens das cenas",
    type=["jpg", "jpeg", "png", "webp"],
    accept_multiple_files=True,
)

cenas_parseadas = parsear_cenas(texto_roteiro_final)
if cenas_parseadas:
    st.write(f"**Cenas identificadas no roteiro:** {len(cenas_parseadas)}")

if st.button("🚀 Gerar Vídeo Completo", type="primary", use_container_width=True):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        st.error("FFmpeg/FFprobe não encontrado no sistema. Verifique o arquivo packages.txt.")
        st.stop()

    if not cenas_parseadas:
        st.error("Nenhuma cena válida encontrada. Use o padrão 'Cena 1: texto...'.")
        st.stop()

    if not imagens_enviadas:
        st.error("Envie pelo menos uma imagem antes de gerar o vídeo.")
        st.stop()

    mapa_imgs = mapear_imagens_por_numero(imagens_enviadas)
    faltando = [num for num, _ in cenas_parseadas if num not in mapa_imgs]
    if faltando:
        st.error(
            f"Faltam imagens para as cenas: {', '.join(map(str, faltando))}. "
            "Verifique se os arquivos têm o número da cena no nome (ex.: 1.jpg, 2.jpg)."
        )
        st.stop()

    barra = st.progress(0, text="Iniciando montagem...")
    status_box = st.empty()
    ajuste_seg = ajuste_sync_ms / 1000.0
    modo_destaque_ativo = estilo_legenda == "Destaque branco/amarelo"
    cor_destaque_ass = CORES_DESTAQUE[cor_destaque_nome]

    with tempfile.TemporaryDirectory() as tmpdir:
        clipes = []
        entradas_dinamicas = []
        tempo_acumulado = 0.0
        total_cenas = len(cenas_parseadas)

        for idx_loop, (num_cena, (fala, mov_cena)) in enumerate(cenas_parseadas, start=1):
            mov_aplicado = resolver_movimento(mov_cena, movimento_padrao, idx_loop - 1)
            status_box.info(f"A processar Cena {num_cena} ({idx_loop}/{total_cenas}) — movimento: {mov_aplicado}...")
            arq_img = mapa_imgs[num_cena]
            ext_img = os.path.splitext(arq_img.name)[1] or ".jpg"
            caminho_img = os.path.join(tmpdir, f"img_{num_cena}{ext_img}")
            with open(caminho_img, "wb") as f:
                f.write(arq_img.getbuffer())

            mp3_path = os.path.join(tmpdir, f"cena_{num_cena}.mp3")
            mp4_path = os.path.join(tmpdir, f"cena_{num_cena}.mp4")

            eventos_palavras = rodar_async(gerar_audio_e_tempos(fala, mp3_path, voz, velocidade))
            dur_mp3 = obter_duracao_midia(mp3_path)
            frames_totais = max(int(round(dur_mp3 * FPS)), 1)

            vf = construir_vf_cena(mov_aplicado, LARGURA, ALTURA, frames_totais, FPS)

            cmd_cena = [
                "ffmpeg", "-y",
                "-loop", "1", "-framerate", str(FPS), "-i", caminho_img,
                "-i", mp3_path,
                "-vf", vf,
                "-t", f"{dur_mp3:.3f}",
                "-r", str(FPS),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
                mp4_path,
            ]
            subprocess.run(cmd_cena, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            clipes.append(mp4_path)

            dur_clipe_real = obter_duracao_midia(mp4_path)

            entradas_cena = montar_legendas_da_cena(
                eventos_palavras=eventos_palavras,
                fala_fallback=fala,
                dur_mp3=dur_mp3,
                dur_clipe_real=dur_clipe_real,
                offset_cena=tempo_acumulado,
                tamanho_grupo=palavras_por_bloco,
                ajuste_seg=ajuste_seg,
                modo_destaque=modo_destaque_ativo,
                cor_destaque_ass=cor_destaque_ass,
            )
            entradas_dinamicas.extend(entradas_cena)

            tempo_acumulado += dur_clipe_real
            barra.progress(int((idx_loop / total_cenas) * 80), text=f"Cena {num_cena} concluída...")

        status_box.info("A unir cenas e a finalizar o vídeo...")
        lista_txt = os.path.join(tmpdir, "lista.txt")
        with open(lista_txt, "w", encoding="utf-8") as f:
            for c in clipes:
                f.write(f"file '{c}'\n")

        video_bruto = os.path.join(tmpdir, "video_bruto.mp4")
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-f", "concat", "-safe", "0", "-i", lista_txt,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k",
                video_bruto,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )

        video_saida = os.path.join(tmpdir, "video_final.mp4")
        if usar_legendas:
            ass_path = os.path.join(tmpdir, "legendas.ass")

            margem_v_ass = max(45, min(int(altura_legenda * 0.9), 260)) if LARGURA < ALTURA else 50
            fonte_ass = max(30, min(int(tamanho_fonte * 1.85), 54)) if LARGURA < ALTURA else 36

            cor_texto = CORES_LETRA[cor_letra_nome]
            cor_fundo_escolhida = CORES_FUNDO[cor_fundo_nome]
            sem_fundo = cor_fundo_nome.startswith("Sem fundo")
            border_style = 1 if sem_fundo else 3
            espessura = (4 if LARGURA < ALTURA else 2) if sem_fundo else (11 if LARGURA < ALTURA else 8)
            cor_borda = "&H00000000" if sem_fundo else cor_fundo_escolhida
            cor_caixa = "&H00000000" if sem_fundo else cor_fundo_escolhida

            cabecalho_ass = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {LARGURA}
PlayResY: {ALTURA}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: RodapeCaixa,DejaVu Sans,{fonte_ass},{cor_texto},{cor_texto},{cor_borda},{cor_caixa},-1,0,0,0,100,100,0,0,{border_style},{espessura},0,2,60,60,{margem_v_ass},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

            with open(ass_path, "w", encoding="utf-8") as f:
                f.write(cabecalho_ass)
                for ini, fim, ped in entradas_dinamicas:
                    f.write(f"Dialogue: 0,{formatar_tempo_ass(ini)},{formatar_tempo_ass(fim)},RodapeCaixa,,0,0,0,,{ped}\n")

            ass_escaped = ass_path.replace("\\", "/").replace(":", "\\:")
            subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-i", video_bruto,
                    "-vf", f"ass='{ass_escaped}'",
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

if "video_pronto_bytes" in st.session_state:
    st.video(st.session_state["video_pronto_bytes"])
    st.download_button(
        label="⬇️ Baixar Vídeo MP4",
        data=st.session_state["video_pronto_bytes"],
        file_name="video_cenas_pronto.mp4",
        mime="video/mp4",
        use_container_width=True,
    )
