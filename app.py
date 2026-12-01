        for idx_loop, (num_cena, fala) in enumerate(cenas_parseadas, start=1):
            status_box.info(f"A processar Cena {num_cena} ({idx_loop}/{total_cenas})...")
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

            vf = (
                f"scale={LARGURA}:{ALTURA}:force_original_aspect_ratio=increase,"
                f"crop={LARGURA}:{ALTURA},"
                f"zoompan=z='min(zoom+0.0007,1.10)':d={frames_totais}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={LARGURA}x{ALTURA}:fps={FPS},"
                f"format=yuv420p"
            )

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
