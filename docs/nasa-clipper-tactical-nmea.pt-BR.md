# NASA Clipper Tactical Wind → Signal K: o que funciona e o que não funciona

*[English version](nasa-clipper-tactical-nmea.md)*

Tirar o vento de um instrumento **NASA Marine Clipper** e colocar no Signal K / OpenPlotter é um beco sem saída clássico nos fóruns. O instrumento *fala* NMEA 0183, mas a saída dele não é um sinal RS-422 padrão, e muita interface comum simplesmente não decodifica.

Esta página documenta tudo o que testamos a bordo do veleiro *Sailing Utopia* em 2026, incluindo o que deu errado, pra ninguém precisar repetir.

**Resumo:** um **conversor USB↔RS-422 isolado**, com o **fio azul do NASA na entrada negativa do receptor (RB / RX−)**, o **preto no terra de sinal (PE)** e o **RA (RX+) jumpeado no PE**. No Signal K, uma conexão NMEA 0183 serial a **4800 baud**, com **"Remove NULL characters" ligado**.

![Fiação](img/wiring.svg)

---

## 1. O hardware exato

| Item | Modelo / detalhes |
|---|---|
| Instrumento de vento | **NASA Marine Clipper Tactical Wind System**: sensor de mastro **TWS-1** + display Clipper True Wind. Cabo do mastro de **3 fios** (vermelho / preto / azul), 20 m |
| Alimentação do NASA | 12 V de um DC-DC **Victron Orion-Tr 12/12-9A (110W) isolado** (o 0 V do instrumento é separado galvanicamente do negativo do barco) |
| Computador | **Raspberry Pi 4 Model B**, OpenPlotter, Raspberry Pi OS (Debian, kernel 6.1.21-v8+, X11/LXDE), Python 3.9.2 |
| Servidor de dados | Signal K server |
| Telas | **Tela touch DSI oficial de 7"** do Raspberry (800×480) + TV 12 V **Cello C2224WS-TRAV** no HDMI (1920×1080) |
| HAT serial (testado, não funcionou pro NASA) | **GeDaD MCS v1.5** (Marine Control Server), 6 portas seriais RS-422 (UART SC16IS752, transceptores LTC2850) |
| Multiplexador NMEA (testado, não funcionou pro NASA) | **ShipModul MiniPlex-41BT** |
| Fonte de GPS | **McMurdo Smartfind M10** AIS classe B, antena de GPS AMEC GA-22 (veja a seção 5) |
| **Interface que funcionou** | **Waveshare USB TO RS485/422 Industrial Grade Isolated Converter**, **SKU 23949**, FT232RL + SP485EEN. Comprado na Amazon.it, **ASIN B0BTBR71PC**, €29,99 (nov/2026) |

## 2. A saída do NASA, como medimos

Pelo [manual do NASA](https://manualmachine.com/nasamarine/tws1/20797927-user-manual), o TWS-1 manda **NMEA 0183, sentença MWV**, com **dez atualizações por segundo**. O cabo do mastro tem três fios:

| Fio | Função |
|---|---|
| **Vermelho** | +12 V |
| **Preto** | 0 V, também a referência do NMEA |
| **Azul** | saída de dados NMEA (MWV) |

O manual manda ligar o **NMEA+ do display no azul** e, se houver entrada de referência, no preto.

O que observamos na prática:

- Sinal **single-ended** no fio azul, referenciado ao preto. Com o multímetro lemos uns **5,7 V** no azul numa sessão mais antiga e **2,10–2,12 V** no bloco de conexão do NASA com dado passando numa sessão posterior (o multímetro DC só mostra uma média do fluxo de bits, então são valores aproximados). Nos bornes da MCS, na outra ponta do cabo, ainda chegavam **2,09 V**, então o cabo não era problema.
- **4800 baud, 8N1**, umas **10 sentenças por segundo**.
- **A polaridade é invertida em relação ao que entradas RS-422 / opto esperam.** Num receptor diferencial, o azul tem que ir na entrada **negativa**. Isso bate com o [relato de outro dono de TWS](https://forum.openmarine.net/showthread.php?tid=4527): AZUL→RXD− funcionou, AZUL→RXD+ (como o manual sugere) não.
- Cada sentença vem precedida de um **byte NUL (0x00)**. Captura crua (o `cat -v` mostra o NUL como `^@`):

  ```
  ^@$WIMWV,21,R,9.8,N,A*0F^M
  ^@$WIMWV,20,R,9.6,N,A*00^M
  ^@$WIMWV,14,R,9.7,N,A*06^M
  ```

  Talker `WI`, `R` = relativo (aparente), velocidade em `N` = nós, `A` = válido. **Os checksums estão corretos** (conferimos). A opção **"Remove NULL characters"** do Signal K resolve o byte NUL.
- Outros donos de Clipper relatam sentenças começando com um `+` ([Segeln-Forum](https://www.segeln-forum.de/thread/85160-nmea0183-windgeber-protokoll-blackbox-dummy-frage/)) e, em [outro tópico](https://www.segeln-forum.de/thread/83264-avnav-nasa-clipper-wind-%C3%BCber-nmea-einbinden/), checksum calculado incluindo o `$` inicial, o que é contra a norma. **O nosso TWS-1 não faz nenhuma das duas coisas.** Se o seu fizer, desligue o "Validate checksum" na conexão do Signal K.

> ⚠️ **Cuidado na hora de ligar.** No TWS-1, encostar o **azul no preto com o sensor ligado zera a calibração de proa** ("dead ahead"). É exatamente assim que o manual manda calibrar. **Desligue** os instrumentos antes de mexer no azul. Se acontecer, recalibre: biruta apontada pra proa (ou o barco bem aproado ao vento, fundeado), encoste um fiozinho entre os parafusos do azul e do preto por um instante e tire.

## 3. O que NÃO funcionou

### 3.1 Entrada do ShipModul MiniPlex-41BT

As entradas do MiniPlex-41BT são **isoladas galvanicamente** e fixas em **4800 baud** (manual: resistência de entrada >800 Ω). O manual manda ligar um talker single-ended com dado → `a` e terra → `b`. Fizemos exatamente isso na In2.

**Resultado:** o monitor do próprio MiniPlex (MPX-Config) mostrou **zero sentenças `$WIMWV`**, enquanto as outras entradas (AIS/GPS) estavam normais e não havia overflow. Não investigamos mais a fundo. A nossa leitura é que a saída fraca, invertida e single-ended do NASA simplesmente não aciona esse estágio de entrada.

(O MiniPlex continua no sistema, no sentido contrário: ele manda o GPS pro display do NASA, pro vento real. Veja a [seção 5](#5-gps-vento-real-no-display-e-posição-pro-windscreen).)

### 3.2 Porta RS-422 da GeDaD MCS v1.5, direto

As portas seriais da MCS v1.5 usam a UART SC16IS752 e transceptores RS-422 marcados **LT 2850** (LTC2850). Do lado dos bornes de cada porta tem um resistor SMD entre A e B (R39, R40, R41… na foto). Com a placa desligada medimos uns **110 Ω** numa porta, o que bate com uma **terminação de 120 Ω**, e não achamos **nenhum jumper** pra desligar.

![Resistores de terminação da MCS v1.5](img/mcs-v1.5-termination-120r.jpg)

O que vimos:

| Ligação na porta da MCS | Resultado |
|---|---|
| Primeira tentativa (set/2026), porta a 4800 baud | LED de RX piscando, mas o `cat -v` só mostrava bytes com o bit alto ligado (`M-…`), sinal típico de polaridade invertida |
| Azul → A−, preto → B+ (sem GND) | 2,09 V na porta, display do NASA ok, mas **LED de RX apagado** e nada no `cat` |
| Azul → B+, preto → A− | LED de RX **aceso fixo**, e o **display do NASA perdeu vento e GPS** |

O sinal chegava na porta, sem dúvida. Não chegamos a fechar o mecanismo exato. O mais provável é uma combinação da polarização interna do receptor com o 0 V do NASA amarrado a outras referências (a Out2 B do MiniPlex e o terra do Pi pela MCS). Paramos de testar porque estava perturbando o instrumento. A solução usual pros Clipper em entradas RS-422 é um estágio condicionador de sinal (veja o conversor em 4.3).

### 3.3 O que não se aplica

- **PICAN-M ou outro HAT:** o conector GPIO do Pi já está ocupado pela MCS, então um segundo HAT não era opção pra gente.

## 4. O que funcionou: USB↔RS-422 isolado

### 4.1 Fiação

**Waveshare USB TO RS485/422 Isolated Converter (SKU 23949).** Os bornes são `PE TA TB RA RB`, e o **PE é o terra de sinal**.

| NASA | Waveshare |
|---|---|
| **Azul** (saída NMEA) | **RB** (recepção −) |
| **Preto** (0 V) | **PE** (terra de sinal) |
| — | **RA jumpeado no PE** |
| — | TA, TB sem uso |

![Bornes do Waveshare](img/waveshare-terminals.jpg)

Observações:

- **Com o RA solto não chegou nada** (LED RXD apagado). **Jumpeando o RA no PE o dado apareceu na hora.** Aterre o RA, não deixe solto.
- A placa tem um **jumper de terminação de 120 Ω** dentro da caixa, e a própria wiki da Waveshare se contradiz sobre o padrão de fábrica. **Dá pra conferir sem abrir:** com o USB desligado, mede ohms entre **RA e RB**. **OL/aberto = terminação desligada (o que você quer)**; ~120 Ω = abra a caixa e passe o jumper de terminação pra NC (FAQ da Waveshare). O nosso deu aberto.
- **Não existe jumper de modo 485/422.** O RS-422 é escolhido só por usar os bornes RA/RB.
- O display do NASA continua funcionando em paralelo, no mesmo par azul/preto.
- **A isolação faz diferença.** Ela mantém o 0 V do NASA separado do terra do Pi, que foi exatamente o que nos pegou na MCS.
- O conversor é full-duplex. Os bornes **TA/TB** podem um dia *mandar* NMEA (o GPS do Signal K pro NASA, referenciado no PE, por exemplo) e liberar o MiniPlex.

### 4.2 Configuração no Linux / Signal K

O FT232RL usa o driver **ftdi_sio**, que já vem no kernel, então não precisa instalar nada:

```bash
dmesg | grep -i -E "ftdi|ttyUSB"
# ... FTDI USB Serial Device converter now attached to ttyUSB0

# olhada rápida no dado cru (instrumentos LIGADOS)
stty -F /dev/ttyUSB0 4800 raw
stdbuf -o0 cat -v /dev/ttyUSB0
```

**Nome fixo pro dispositivo.** O `ttyUSB0` pode mudar se você plugar outros adaptadores USB serial:

```bash
udevadm info -a -n /dev/ttyUSB0 | grep -m1 'ATTRS{serial}'
#   ATTRS{serial}=="XXXXXXXX"
echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{serial}=="XXXXXXXX", SYMLINK+="ttyOP_wind"' \
  | sudo tee /etc/udev/rules.d/99-wind.rules
sudo udevadm control --reload-rules && sudo udevadm trigger && sudo udevadm settle
ls -l /dev/ttyOP_wind
```

**Signal K** (Admin → Server → Data Connections → Add):

| Campo | Valor |
|---|---|
| Data Type | NMEA 0183 |
| NMEA 0183 Source | Serial |
| Serial port | `/dev/ttyOP_wind` |
| Baud rate | 4800 |
| ID | `wind` |
| Validate Checksum | ligado (os checksums do nosso TWS-1 são válidos) |
| **Remove NULL characters** | **ligado** |

Depois confira no Data Browser `environment.wind.angleApparent` (radianos) e `environment.wind.speedApparent` (m/s). **Os instrumentos precisam estar ligados**, senão simplesmente não tem nada pra ver.

### 4.3 Outros caminhos relatados pela comunidade

- **Outros adaptadores USB↔RS-422:** um [DTech USB2 RS422/RS485 funcionou num Tactical Wind](https://forum.openmarine.net/showthread.php?tid=4527) com PRETO→GND e AZUL→RXD− (AZUL→RXD+ não funcionou).
- **Digital Yacht NMEA to USB adaptor:** um dono [conta que ligou um masthead NASA Clipper de 3 fios no OpenPlotter de um Pi 4 com ele](https://forum.openmarine.net/showthread.php?tid=3211) (o tópico não mostra o dado chegando no Pi).
- **Conversor de nível DIY**: o [conversor RS422 da Open-Boat-Projects pra Clipper wind](https://open-boat-projects.org/en/rs422-konverter-fuer-nasa-clipper-windinstrumente/) usa um LM358 (os dois comparadores pra um canal) e um 7805, alimentado pelo próprio instrumento. Ele transforma o sinal unipolar de 5 V num par diferencial de verdade (A+/A−), capaz de acionar uma entrada RS-422 como a da MCS.

## 5. GPS: vento real no display e posição pro windscreen

O sistema de vento também usa GPS, que vem do transponder AIS **McMurdo Smartfind M10** (antena de GPS AMEC GA-22). O M10 tem duas portas NMEA 0183: a **#1** nos fios cinza (TX+) / amarelo (TX−) e a **#2** nos fios marrom (TX+) / azul (TX−). O padrão de fábrica do manual é #1 a 38400 e #2 a 4800 baud, e o baud é configurável; **no nosso está ao contrário: #1 a 4800, #2 a 38400**. O M10 transmite RMC e GGA, entre outras sentenças. Usamos as duas portas:

![Sistema](img/system.svg)

| De | Pra | Pra quê |
|---|---|---|
| M10 #1 (cinza/amarelo, 4800) | MiniPlex-41BT **In1** | GPS entrando no multiplexador |
| MiniPlex **Out2 A** (4800) | bloco de conexão do NASA, **"NMEA INPUT FROM LOG OR GPS"** | vento real no display Clipper True Wind |
| MiniPlex **Out2 B** | 0 V do NASA | referência dessa entrada single-ended |
| M10 #2 (marrom/azul, 38400) | MCS v1.5, porta serial `/dev/ttySC3` → Signal K a 38400 | posição, SOG (e AIS) no Signal K |

Observações:

- O MiniPlex tem que estar em **modo Hub**: pelo manual, só no Hub a Out2 leva os dados das entradas In. A Out2 é fixa em 4800 baud, e o display do NASA aceitou nessa velocidade.
- **A nossa ligação da Out2 não é a do manual do MiniPlex pra receptor single-ended.** O manual manda: dado na **A**, **B** desligada, e o terminal **Com** do multiplexador no terra do instrumento. A nossa Out2 também alimenta o ICOM em diferencial (A e B), então a B já está em uso, e o 0 V do NASA vai na **B** em vez do Com. Funciona: o vento real aparece no display. Do jeito do manual, o 0 V do NASA ficaria ligado no Com do MiniPlex; o manual só descreve as *entradas* do MiniPlex como isoladas, então isso poderia juntar a alimentação isolada do NASA com o negativo do barco. Não testamos.
- O manual do NASA só diz que o display mostra vento real "quando ligado a um log ou GPS"; não lista quais sentenças ele lê. Com GPS, a velocidade do barco é o SOG (sobre o fundo), então, com corrente, o vento real sai em relação ao fundo, não à água.
- Uma saída talker do MiniPlex aciona até quatro instrumentos (manual). A nossa aciona a entrada do NASA e, em paralelo, a entrada de GPS do rádio VHF **ICOM IC-M423G**.
- O MiniPlex **não** está ligado no Pi. O vento chega no Pi só pelo Waveshare (seção 4), e o GPS só pela MCS.
- **O que o windscreen faz com o GPS** (opcional): `navigation.position` dá a altura do sol pro modo noite automático e fica gravada com cada recorde; `navigation.speedOverGround` abaixo de 0,6 nó mostra o selo "fundeado · aparente ≈ real". Sem GPS, todo o resto funciona e o modo noite usa uma posição fixa.

## 6. Checklist de diagnóstico

1. **Instrumentos ligados?** O display do NASA tem que estar mostrando vento.
2. **O Linux viu o conversor?** Confira com `dmesg`.
3. **O LED RXD pisca?** Se não: o RA está no PE? O azul está no RB (e não no RA)?
4. **Terminação desligada?** RA–RB tem que dar aberto com o USB desligado.
5. **Dado cru:** `stty -F /dev/ttyUSB0 4800 raw; stdbuf -o0 cat -v /dev/ttyUSB0`. Use o `stdbuf -o0`: sem ele o `cat -v` segura a saída em buffer e parece vazio.
6. **Nada no Signal K, mas o `cat` mostra `$WIMWV`?** Ligue o "Remove NULL characters". Se o seu manda `+` na frente ou checksum fora da norma, teste também com o "Validate Checksum" desligado.
7. **Caracteres lixo?** Baud errado (tem que ser 4800) ou polaridade: passe o azul pro outro borne de recepção e ligue o que sobrar no PE.

## 7. Referências

**Manuais e datasheets**
- NASA Marine, manual do *Clipper Tactical Wind System* (TWS-1): fiação, 10 atualizações/s, MWV, calibração de proa ("dead ahead"). [Cópia online](https://manualmachine.com/nasamarine/tws1/20797927-user-manual)
- ShipModul, *MiniPlex-41BT NMEA-0183 multiplexer Manual* (V2.0, firmware 2.8.1): entradas isoladas fixas em 4800 baud, ligação de talker single-ended, resistência de entrada >800 Ω; o que sai na Out2 no modo Hub; uma saída talker aciona até quatro instrumentos.
- McMurdo, manual do *Smartfind M10*: cores do cabo e baud de fábrica das portas NMEA #1/#2 (§2.6), baud configurável (§2.7), sentenças suportadas (§5.4).
- GeDaD, *MCS Marine Control Server* quick launch (UARTs SC16IS752). [ManualsLib](https://www.manualslib.com/manual/1836033/Gedad-Mcs.html)
- Waveshare, wiki do *USB TO RS485/422*: nomes dos bornes (PE, TA, TB, RA, RB), jumper de 120 Ω (a página diz tanto "desligado por padrão" quanto "ligado por padrão"; o FAQ manda passar o jumper pra NC), LEDs. [Wiki](https://waveshare.com/wiki/USB_TO_RS485/422) · [Página do produto, SKU 23949](https://www.waveshare.com/product/usb-to-rs485-422.htm)

**Relatos da comunidade**
- Fórum OpenMarine, Tactical Wind num adaptador DTech USB RS422 (AZUL→RXD−): [tid=4527](https://forum.openmarine.net/showthread.php?tid=4527)
- Fórum OpenMarine, masthead NASA Clipper num Pi 4 com adaptador Digital Yacht: [tid=3211](https://forum.openmarine.net/showthread.php?tid=3211)
- Segeln-Forum, sentenças do Clipper começando com `+`: [tópico 85160](https://www.segeln-forum.de/thread/85160-nmea0183-windgeber-protokoll-blackbox-dummy-frage/)
- Segeln-Forum, checksum do Clipper calculado incluindo o `$`: [tópico 83264](https://www.segeln-forum.de/thread/83264-avnav-nasa-clipper-wind-%C3%BCber-nmea-einbinden/)
- Open-Boat-Projects, conversor RS422 pra instrumentos de vento NASA Clipper (LM358 + 7805): [artigo](https://open-boat-projects.org/en/rs422-konverter-fuer-nasa-clipper-windinstrumente/)

O resto desta página (tensões, comportamento dos LEDs, capturas cruas, o que funcionou e o que não) é medição nossa, a bordo do *Sailing Utopia*.
