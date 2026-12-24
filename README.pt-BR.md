# windscreen: tela de vento pra tempestade, no Signal K

*[English version](README.md)*

Uma tela de vento em tela cheia pro Raspberry Pi com **Signal K / OpenPlotter**, feita pra quando você está fundeado, ventando forte, e não quer sair lá fora pra olhar o instrumento.

**Ela abre sozinha na telinha quando você liga o instrumento de vento, não deixa a tela apagar enquanto chega dado, e fecha quando você desliga.** E ainda guarda o histórico de rajadas e os recordes, pra mostrar pros amigos o que o barco aguentou. 😄

Feito a bordo do veleiro *Sailing Utopia* (Skysail 39), com um NASA Clipper Tactical Wind, um Raspberry Pi 4 e a DSI oficial de 7".

![Dia](docs/img/screen-day.png)

| Modo noite (automático depois do pôr do sol) | Hall da fama |
|---|---|
| ![Noite](docs/img/screen-night.png) | ![Hall da fama](docs/img/hall-of-fame.png) |

![A bordo](docs/img/real-dsi-night.jpg)

<img src="docs/img/phone-portrait.png" width="260" alt="Celular em pé">

> **Vai ligar um NASA Clipper no Signal K?** Comece pelo **[guia do NASA Clipper Tactical](docs/nasa-clipper-tactical-nmea.pt-BR.md)**. Lá está exatamente qual interface funcionou (e quais não), e por quê.

## O que tem

- **Velocidade do vento gigante** ao vivo (suavizada, entrada a 10 Hz), com **força Beaufort** e nome, mais tendência (aumentando / estável / diminuindo).
- **Mostrador do ângulo aparente** com setores de bolina vermelho/verde, agulha colorida por bordo, e uma faixa mostrando **o quanto o barco girou no fundeio** nos últimos 10 min.
- **Rajada (10 min)** pelo critério da OMM: a maior média de 3 segundos, não um pico isolado. Também **média 10 min**, **média 2 min**, **máximo da sessão** e **recorde histórico** (o máximo do dia está na API).
- **Gráfico** de 15 min / 1 h / 6 h / 24 h: média em linha, rajada em faixa e linha de referência do máximo da sessão, com tooltip no toque.
- **Mini-gráficos** de 15 min do ângulo e da média.
- Selo **"fundeado · aparente ≈ real"** quando o SOG do GPS está perto de zero. Sem sensor de proa, esse é o rótulo honesto.
- **Hall da fama**: o recorde histórico (data, hora, posição, Beaufort, pico instantâneo) e os **30 dias mais ventosos**.
- Banner **"NOVO RECORDE"** (com troféu) quando a tempestade bate a marca ([print](docs/img/new-record.png)).
- **Modo noite vermelho**, ligado sozinho pela **altura do sol** calculada com a posição do GPS (ou forçado em dia/noite). Sem GPS, usa uma posição fixa de reserva (40,7° N, 8,5° E, Sardenha), definida no `static/index.html`.
- **Kiosk que acompanha o instrumento**: chegou dado → o Chromium abre em tela cheia no monitor certo (achado pelo `xrandr`) e o X fica acordado; parou por ~30 s → fecha e volta o apagar normal da tela. O botão **×** (só no próprio kiosk) fecha a tela até os instrumentos serem desligados e ligados de novo.
- **Avisos de "sem sinal" e "sem conexão"**: quando o instrumento para de mandar, ou a página perde o `windscreen.py`, a tela avisa em vez de congelar no último valor.
- Também na rede: `http://<pi>:8099/` no celular ou tablet. **Layout responsivo único**: o mesmo código se ajusta a DSI, TV, tablet e celular, deitado ou em pé (em pé os blocos empilham na largura toda).
- **Armazenamento**: blocos de 5 s em SQLite (1 ano por padrão) + **resumo diário permanente**, então os recordes nunca se perdem. Os blocos são gravados uma vez por minuto numa transação só (e ao encerrar), para poupar o cartão SD.
- **Sem dependências**: só a biblioteca padrão do Python 3.7+ e um HTML único. Funciona offline no mar.

Idioma da interface: **português (pt-BR)** por enquanto. PRs de i18n são bem-vindos.

## Hardware

O que usamos (qualquer coisa que coloque `environment.wind.*` no Signal K deve funcionar):

| Peça | A nossa |
|---|---|
| Sensor de vento | NASA Marine Clipper Tactical Wind (TWS-1, 3 fios) |
| Interface NMEA | **Waveshare USB TO RS485/422 Isolated Converter, SKU 23949**. Veja o [guia](docs/nasa-clipper-tactical-nmea.pt-BR.md) |
| Computador | Raspberry Pi 4 Model B, OpenPlotter (Raspberry Pi OS, X11/LXDE) |
| Servidor | Signal K server |
| Tela | Tela touch DSI oficial de 7" (800×480), junto com uma TV 12 V Cello C2224WS-TRAV no HDMI (1920×1080) |
| GPS (opcional) | Qualquer coisa que mande `navigation.position` / `speedOverGround`. O nosso: AIS McMurdo Smartfind M10, entrando no Signal K pelo HAT GeDaD MCS v1.5; o mesmo M10 também alimenta o display do NASA (por um MiniPlex-41BT) pro vento real. Veja [o guia, seção 5](docs/nasa-clipper-tactical-nmea.pt-BR.md#5-gps-vento-real-no-display-e-posição-pro-windscreen) |

## Como funciona

![Sistema](docs/img/system.svg)

```
NASA TWS-1 ──NMEA 0183──▶ Waveshare (isolado) ──USB──▶ Signal K ◀── MCS (ttySC3) ◀── GPS do M10 (opcional)
                                                         │ websocket (environment.wind.*, navigation.*)
                                                         ▼
                                                   windscreen.py ── SQLite (histórico, recordes)
                                                    │        │
                        HTTP + Server-Sent Events ◀─┘        └─▶ Chromium kiosk na DSI
                        (página na :8099)                        + flag /dev/shm/wind_active
```

O `windscreen.py` roda como serviço systemd. Ele assina o Signal K por WebSocket, calcula as estatísticas, grava o histórico e serve a página. Quando o vento está chegando há ~2 s, ele cria `/dev/shm/wind_active`, acorda o X (`xset s reset`, `xset dpms force on`, repetidos a cada 10 s) e abre o Chromium em kiosk no monitor configurado. Uns 30 s depois que o dado para, ele fecha o navegador e remove o flag.

Com duas telas, ligar/desligar a TV HDMI muda o layout: o windscreen percebe (a cada 3 s), reabre o kiosk no monitor certo e prende o touch nele de novo. O hotplug também pode fazer o Chromium jogar a janela pra tela principal sem a DSI mudar de posição, então a página do kiosk informa a cada 2 s onde está de verdade; se ficar 3 s fora da DSI, o windscreen reabre ela lá.

Um valor velho que o Signal K reenvia ao reconectar **não** abre a tela. É preciso fluxo de verdade (≥3 amostras em 5 s, com timestamp recente; funciona até com instrumento de 1 Hz).

## Instalação

No Pi, com o usuário do desktop (ex.: `pi`):

```bash
git clone https://github.com/modafocabr/windscreen.git ~/windscreen-src
cd ~/windscreen-src
bash install.sh
```

Mantenha o clone separado do `~/windscreen`, que é onde o instalador coloca o app e os seus dados.

O instalador:
- copia o app pra `~/windscreen`,
- cria e inicia o `windscreen.service`,
- cria o `~/windscreen/windscreen.env` a partir do exemplo,
- se você usa o script opcional de backlight `~/screen-idle.sh` ([tools/screen-idle.sh](tools/screen-idle.sh)), ajusta ele pra nunca apagar a tela enquanto a tela de vento estiver aberta (com backup). O instalador não instala esse script: copie pra `~/screen-idle.sh` e siga as notas no começo dele (autostart, `xprintidle`, caminho do backlight).

O instalador aceita duas variáveis opcionais: `WS_DEST` (pasta de instalação, padrão `~/windscreen`) e `WS_IDLE_SCRIPT` (script de backlight a ajustar, padrão `~/screen-idle.sh`). A cópia em `tools/` já vem com a linha do windscreen, então fica como está.

Log: `journalctl -u windscreen -f` · Remover: `bash uninstall.sh` (mantém o histórico).

### Atualizar

```bash
cd ~/windscreen-src && git pull && bash install.sh
```

O histórico e o `windscreen.env` são mantidos. O que mudou em cada versão está no [CHANGELOG.md](CHANGELOG.md) (em inglês).

### Requisitos

- Signal K recebendo o vento em `environment.wind.speedApparent` / `angleApparent`. Com a segurança do Signal K ligada, ou o "Allow Readonly Access" fica ativo, ou o windscreen precisa de um token (veja abaixo).
- Desktop em **X11**. Wayland (o padrão do Raspberry Pi OS Bookworm) não é suportado, porque o kiosk depende de `xrandr`, `xset` e `xinput`. Pra trocar: `sudo raspi-config` → Advanced Options → Wayland → X11.
- Python 3.7+, `chromium-browser` (ou `chromium`), `xset` e `xrandr` (x11-xserver-utils), e `xinput` pro mapeamento do touch. O instalador avisa se faltar alguma coisa.

### Signal K com segurança

Se o "Allow Readonly Access" estiver desligado no Signal K (Security → Settings), o servidor aceita a conexão mas não manda nada sem login. O windscreen percebe, avisa no log e a página mostra **"O SIGNAL K PEDE LOGIN"**. Dê a ele um token só de leitura:

1. No admin do Signal K, **Security → Users → Add**: User ID `windscreen`, qualquer senha (ela não é usada), Permissions **Read Only**, e **Apply**.
2. No Pi, gere o token desse usuário e salve onde o windscreen procura:
   ```bash
   (umask 077; "$(npm root -g)/signalk-server/bin/signalk-generate-token" -u windscreen -e 10y -s ~/.signalk/security.json > ~/windscreen/sk-token)
   chmod 600 ~/windscreen/sk-token
   sudo systemctl restart windscreen
   ```
   O `-e 10y` é a validade do token. Se o `npm root -g` apontar pra um lugar sem o signalk-server, procure o `signalk-generate-token` com `which signalk-generate-token`.
3. O log deve mostrar `conectado ao SignalK ... com token`.

O token só tem as permissões do usuário `windscreen`, então ele lê mas nunca altera nada. Ele para de valer se o usuário for apagado ou se a chave secreta do servidor mudar; aí a página avisa que o token foi recusado e é só gerar outro. O arquivo `sk-token` é mantido pelo instalador e pelo desinstalador.

### Configuração

Edite `~/windscreen/windscreen.env` e depois rode `sudo systemctl restart windscreen`:

| Variável | Padrão | |
|---|---|---|
| `WS_MONITOR` | `DSI` | monitor onde abrir (procurado no `xrandr --listmonitors`) |
| `WS_GEOMETRY` | *(auto)* | força `x,y,larg,alt` |
| `WS_TOUCH` | `ft5x06` | touch preso nesse monitor (reaplicado quando o layout muda); vazio = não mexe no touch |
| `WS_NO_DPMS` | `1` | desliga protetor de tela/DPMS do X, pra ele nunca apagar o painel; o apagar fica só com o backlight |
| `WS_KIOSK` | `1` | `0` = não abre navegador, só serve a página |
| `WS_HTTP_BIND` / `WS_HTTP_PORT` | `0.0.0.0` / `8099` | página e API; `127.0.0.1` = só o Pi (ex.: atrás do Caddy no Pi) |
| `WS_ALLOWED_HOSTS` | `openplotter,openplotter.local` | nomes aceitos no cabeçalho `Host` (IPs e `localhost` sempre são); ponha aqui o seu domínio. Protege contra DNS rebinding |
| `WS_ALLOWED_NETS` | LANs privadas, Tailscale `100.64.0.0/10`, loopback | quem pode abrir a página; atrás do Caddy no Pi, vale o último endereço do `X-Forwarded-For`. `127.0.0.0/8,::1/128,100.64.0.0/10,fd7a:115c:a1e0::/48` = só o Pi e o Tailscale |
| `WS_MAX_CONNS` | `64` | conexões simultâneas de fora do Pi |
| `WS_MAX_STREAMS` | `16` | páginas abertas ao vivo ao mesmo tempo (Server-Sent Events), contando o proxy |
| `SK_HOST` / `SK_PORT` | `127.0.0.1` / `3000` | servidor Signal K |
| `WS_SK_TOKEN_FILE` | `~/windscreen/sk-token` | arquivo com o token do Signal K (veja acima) |
| `WS_SK_TOKEN` | *(vazio)* | o próprio token; tem prioridade sobre o arquivo |
| `WS_RETENTION_DAYS` | `365` | histórico detalhado; o resumo diário é eterno |
| `WS_CLOCK_READY_FILE` | *(vazio)* | o histórico só é gravado depois que esse arquivo existir (ex.: criado pelo seu script de hora pelo GPS); vazio = espera o kernel marcar o relógio como sincronizado (veja "Relógio e corte de energia") |
| `WS_CLOCK_WAIT` | `1` | `0` = grava o histórico na hora, sem conferir o relógio (ex.: Pi com RTC de bateria e sem NTP) |
| `WS_FLAG` | `/dev/shm/wind_active` | flag pros seus próprios scripts (a linha do `screen-idle.sh` espera o caminho padrão) |
| `WS_DB` | `~/windscreen/wind.db` | banco SQLite |
| `WS_DISPLAY` / `WS_XAUTHORITY` | `:0` / `~/.Xauthority` | display do X usado pelo kiosk e pelas ferramentas do X |
| `WS_PROFILE` | `~/.windscreen-chromium` | perfil do Chromium do kiosk |
| `WS_ANCHOR_FLAG` | `/dev/shm/anchor_screen` | arquivo-sinal do anchorscreen (ver abaixo); vazio = ignora |

### Dividindo a DSI com o anchorscreen

O [anchorscreen](https://github.com/modafocabr/anchorscreen) (alarme de âncora) pode dividir a DSI. Enquanto a janela
dele estiver aberta na DSI (âncora no fundo), ele mantém `/dev/shm/anchor_screen`, renovado a cada 10 s; enquanto esse
sinal estiver renovado (menos de 60 s) o windscreen não abre a própria janela, e o anchorscreen mostra vento e âncora lado a lado na janela dele, usando o
layout compacto desta página (`?layout=half`, 400x480: vento ao vivo em cima, rajada e máximos embaixo). O resto
não muda: o windscreen continua detectando os instrumentos, guardando o histórico e o sinal `/dev/shm/wind_active`.
Sem o anchorscreen instalado, nada muda.

## API

| Endpoint | |
|---|---|
| `GET /api/state` | valores atuais, rajada/média, sessão, dia, recorde, giro, posição |
| `GET /api/history?range=15m\|1h\|6h\|24h` | séries reduzidas (média, rajada, ângulo) |
| `GET /api/top` | recorde + 30 dias mais ventosos |
| `GET /api/stream` | Server-Sent Events: `live` (~5 Hz) e `state` (1 Hz); `bye` logo antes de o servidor fechar um stream de propósito (a cada 10 min, nunca para a tela do próprio Pi), para a página reabrir na hora |
| `POST /api/dismiss` | fecha o kiosk até o próximo ciclo do instrumento; só do próprio Pi, com o cabeçalho `X-Windscreen: 1` |
| `POST /api/where` | usado pela página do kiosk (`?kiosk=1`) pra informar a posição da janela; só localhost |

Use `?theme=day|night` pra forçar o tema, `?layout=half` pro layout compacto de meia tela e `?testebanner` pra
ver o banner de recorde.

## Testar sem barco

```bash
python3 tools/sim_signalk.py 3000 &                         # Signal K falso, com rajadas
WS_KIOSK=0 WS_TOUCH= WS_NO_DPMS=0 WS_DB=/tmp/wind.db WS_FLAG=/tmp/wind_active python3 windscreen.py
# abra http://localhost:8099/
```

`SIM_ANGLE=180 python3 tools/sim_signalk.py 3000` centraliza o vento simulado pela popa (padrão 20°), bom pra testar a virada de ±180°.

## Observações

- O vento é **aparente**. Sem sensor de proa (bússola), não dá pra ter a direção do vento real. Fundeado, aparente ≈ real.
- Rajada = maior média de 3 s em 10 min (critério OMM); "pico" = maior amostra isolada.
- **DSI oficial de 7" e o apagar do X:** no nosso Pi, o protetor de tela/DPMS do X (600 s) apagava a imagem mesmo com o backlight aceso, e o touch parava de responder com `edt_ft5x06 ... error: -121` no `dmesg`. A nossa suspeita é que o controlador do touch perde energia quando o DRM desliga o painel. Por isso o windscreen desliga o DPMS do X por padrão (`WS_NO_DPMS=1`) e deixa o apagar só pro backlight. (Depois descobrimos que o nosso touch também tinha defeito de hardware, então rodamos com o módulo `edt_ft5x06` na blacklist e usamos mouse.)
- **Domínio próprio com HTTPS:** o windscreen pode ficar atrás do Caddy (por exemplo `https://vento.exemplo.com.br/` pelo Tailscale), junto com o anchorscreen; os passos estão no README do anchorscreen, ["Seu próprio domínio com HTTPS"](https://github.com/modafocabr/anchorscreen/blob/main/README.pt-BR.md#seu-pr%C3%B3prio-dom%C3%ADnio-com-https-opcional). Atrás do proxy toda requisição vem de 127.0.0.1, então requisição com cabeçalho de proxy (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`) nunca conta como o kiosk, e a checagem de rede usa o último endereço do `X-Forwarded-For`. Ponha o domínio no `WS_ALLOWED_HOSTS` do `~/windscreen/windscreen.env` (`WS_ALLOWED_HOSTS=openplotter,openplotter.local,vento.exemplo.com.br`), senão a página responde 421.
- **Relógio e corte de energia:** o Raspberry Pi não tem relógio com bateria (o Pi 5 aceita um). Depois de um corte de energia ele liga com a última hora salva pelo `fake-hwclock` (até uma hora atrasada) até o chrony (internet) ou uma fonte de hora pelo GPS acertar, o que pode levar de segundos a muitos minutos no mar. Amostras gravadas com esse relógio cairiam em horários antigos. Por isso o windscreen só grava o histórico quando o relógio é confiável: com `WS_CLOCK_READY_FILE`, quando esse arquivo existir; sem ele, quando o kernel marcar o relógio como sincronizado (lido pelo `adjtimex`, com a mesma regra do `System clock synchronized: yes` do `timedatectl`: erro máximo abaixo de 16 s; fora do Linux, ou se o `adjtimex` falhar, não espera). Só fontes do tipo NTP (chrony, ntpd, systemd-timesyncd) avisam o kernel: hora acertada com `date`, ou pelo plugin `set-system-time` do Signal K, nunca conta como sincronizada, então nesses casos use o `WS_CLOCK_READY_FILE` (com o seu próprio sinal) ou `WS_CLOCK_WAIT=0`. Até lá a tela funciona normal e os blocos de 5 s esperam na memória (até 6 horas); quando o relógio fica confiável eles são gravados e, se o relógio deu um salto nesse meio tempo, a hora deles é corrigida pelo relógio monotônico (`CLOCK_BOOTTIME`, que conta também o tempo suspenso). O recorde espera na memória do mesmo jeito. Outras proteções: dois blocos com a mesma hora são juntados, nunca substituídos; uma amostra mais de 60 s mais antiga que a mais nova gravada é recusada (com log no máximo a cada 10 minutos); com o relógio confiável, amostras gravadas mais de 5 minutos no futuro (de quando o relógio esteve adiantado) saem do histórico para a tabela `samples_future` (conferido a cada gravação, então também quando o relógio adiantou e voltou com o windscreen rodando), e os dias futuros para `days_future`, para não travarem as novas nem colidirem com elas depois; e o histórico antigo só é apagado com o relógio confiável e com uma amostra do último dia, no máximo 2 dias por rodada diária (senão um relógio um ano adiantado apagaria tudo).
- O recorde é tão bom quanto o seu sensor e a instalação dele no mastro. 😉

## Referências

- Definição de rajada: OMM, "valor máximo, no ciclo de observação, da média móvel de 3 segundos da velocidade do vento" ([WMO OSCAR, wind gust](https://space.oscar.wmo.int/variables/view/wind_gust); veja também o [WMO Guide to Instruments and Methods of Observation, WMO-No. 8](https://community.wmo.int/node/37733)).
- Altura do sol pro modo noite automático: [NOAA GML, General Solar Position Calculations](https://gml.noaa.gov/grad/solcalc/solareqns.PDF) (equações de baixa precisão, mais que suficientes pra dia/noite).
- Limites da escala Beaufort em nós: [Met Office, Beaufort wind force scale](https://metoffice.gov.uk/guide/weather/marine/beaufort-scale).
- Caminhos do Signal K usados (`environment.wind.*`, `navigation.position`, `navigation.speedOverGround`): [especificação do Signal K](https://signalk.org/specification/latest/).
- Tudo sobre a fiação do NASA e as interfaces que testamos: [guia do NASA Clipper Tactical](docs/nasa-clipper-tactical-nmea.pt-BR.md#7-referências), com as referências dele.

## Licença

MIT, © Matheus Rocha, veleiro *Sailing Utopia*.
