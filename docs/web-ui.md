# Painel web local

Aplicação aiohttp que serve, no navegador da máquina local, três coisas ao
mesmo tempo:

1. **Mapa OSM** com a posição de cada aeronave (Leaflet + tiles do
   OpenStreetMap, atualizado a cada 5 s);
2. **Telemetria do Raspberry Pi** (modelo, kernel, uptime, carga, memória,
   disco, temperatura, undervoltage/throttling, estado do `dump1090-fa`, do
   watchdog e do dongle);
3. **Últimos registros do banco** (histórico gravado pelo ingestor).

## Como rodar

```bash
python -m src.webapp        # só a interface
python -m src.main          # provisiona o Pi (dump1090 + watchdog) e sobe a interface
```

A página fica em `http://localhost:8080` (porta em `LOCAL_PORT`).

## Fonte dos dados

As posições **não** são decodificadas de Beast/CPR por este projeto: o
`dump1090-fa` já entrega tudo pronto em `/run/dump1090-fa/aircraft.json`
(callsign, altitude, velocidade, rumo, taxa vertical). O ingestor lê esse
arquivo a cada `INGEST_INTERVAL` segundos — por SSH (`sudo -n cat`), sem abrir
nenhuma porta extra no Pi.

### Distância, altitude e azimute

Com `RECEIVER_LATITUDE`/`RECEIVER_LONGITUDE` preenchidos, cada linha gravada em
`aircraft_reports` leva também:

| Coluna | Cálculo |
| --- | --- |
| `distance_km` | distância geodésica (haversine, raio médio 6371,0088 km) do receptor até a aeronave, 2 casas |
| `azimuth` | rumo inicial do receptor para a aeronave, 0–360° (0 = norte), 1 casa |
| `altitude` | altitude barométrica em pés, já fornecida pelo dump1090 |

O cálculo vive em `src/geo.py` e roda na ingestão (`IngestionService.
add_relative_position`), então vale tanto para as linhas do banco quanto para o
`/api/aircraft` e o popup do mapa. Sem as coordenadas, as colunas ficam nulas.

As mesmas coordenadas são passadas ao decodificador (`--lat`/`--lon`), o que
melhora a decodificação de posições atmosféricas (CPR local).

Para isso o serviço precisa da opção `--write-json`. Em instalações por código
(unit gerada pelo app) isso é automático:

```text
ExecStart=/usr/local/bin/dump1090-fa --quiet --device-index 0 --net \
  --net-bo-port 30005 --json-location-accuracy 1 \
  --write-json /run/dump1090-fa --write-json-every 1
RuntimeDirectory=dump1090-fa
```

`RuntimeDirectory=` recria `/run/dump1090-fa` a cada boot (é tmpfs). O app
verifica isso em `Dump1090Service.ensure_json_output()`.

Em uma instalação pelo pacote FlightAware (unit própria), adicione a opção em
`/etc/default/dump1090-fa`:

```bash
DECODER_OPTIONS="--write-json /run/dump1090-fa --write-json-every 1"
```

Se preferir expor o HTTP do dump1090, basta apontar a URL direta:

```toml
DUMP1090_JSON_URL = "http://192.168.10.2:8080/data/aircraft.json"
```

(a URL tem precedência sobre o caminho via SSH).

## Ingestão no PostgreSQL

Cada ciclo grava uma linha em `aircraft_reports` **somente** quando:

* é a primeira vez que a aeronave aparece, ou
* ela se deslocou mais de `INGEST_MIN_DELTA` graus, ou
* a última linha dela tem mais de `INGEST_MAX_AGE` segundos.

Sem esse filtro um receptor movimentado gravaria dezenas de milhares de linhas
idênticas por hora. Aeronaves sem posição (só `hex`) não são gravadas.

O banco é opcional: se o PostgreSQL estiver fora, a interface continua no ar,
o mapa passa a mostrar as **últimas posições conhecidas** (marcadas como
desatualizadas) e o erro aparece na faixa amarela do topo.

## API

| Rota | Conteúdo |
| --- | --- |
| `GET /` | a página (HTML/CSS/JS único, sem build) |
| `GET /api/status` | telemetria + estado do feed + contadores do banco |
| `GET /api/aircraft` | posições ao vivo (`stale: true` quando vem do banco) |
| `GET /api/reports?limit=N` | últimas N linhas do histórico (máx. 1000) |
| `GET /health` | resumo (`healthy` / `degraded`) para scripts |

Exemplo:

```bash
curl -s localhost:8080/api/status | python -m json.tool
curl -s "localhost:8080/api/reports?limit=5"
```

## Configuração

| Chave | Padrão | Descrição |
| --- | --- | --- |
| `WEB_ENABLED` | `true` | Sobe a interface junto com `python -m src.main` |
| `LOCAL_HOST` / `LOCAL_PORT` | `0.0.0.0` / `8080` | Endereço da interface |
| `INGEST_ENABLED` | `true` | Liga o gravador do histórico |
| `INGEST_INTERVAL` | `10` | Segundos entre leituras do `aircraft.json` |
| `INGEST_MIN_DELTA` | `0.0005` | Deslocamento (graus) para gravar nova linha |
| `INGEST_MAX_AGE` | `60` | Grava mesmo parado a cada N segundos |
| `TELEMETRY_INTERVAL` | `10` | Segundos entre coletas de telemetria |
| `REPORTS_DEFAULT_LIMIT` | `100` | Linhas exibidas na tabela |
| `DUMP1090_JSON_PATH` | `/run/dump1090-fa/aircraft.json` | Arquivo lido via SSH |
| `DUMP1090_JSON_URL` | `""` | Se preenchido, lê por HTTP em vez de SSH |
| `RECEIVER_LATITUDE` / `RECEIVER_LONGITUDE` | vazio | Posição da antena; habilita `distância`/`azimute` e o `--lat/--lon` do dump1090 |
| `RTLSDR_GAIN` | `20` | Ganho em dB. `0` = não passa `--gain` (o AGC do dump1090 escolhe o **máximo**, 49,6 dB, que satura o ADC) |

## Diagnóstico

| Sintoma na página | Causa provável |
| --- | --- |
| pill **dongle ausente** | dongle caiu do barramento (ver [Crash recovery](recovery.md)) |
| pill **dump1090** ≠ active | serviço parado; veja `journalctl -u dump1090-fa` |
| faixa amarela com `No such file or directory` | serviços reiniciando (o arquivo volta em ~5 s) |
| **aeronaves 0** com tudo verde | RF silencioso: antena desconectada ou sinal insuficiente |
| **Throttled** com `0x…5` | undervoltage agora (bit 0) + throttling (bit 2) → fonte/cabo inadequados |
| faixa amarela com `aircraft.json is empty` | `--write-json` desativado no serviço |
| **Linhas no banco 0** | sem aeronaves com posição, ou PostgreSQL indisponível |

### "Aceitos/min = 0" com milhões de CRC ruins

O painel mostra quatro números do próprio `stats.json` do dump1090:

| Cartão | Significado |
| --- | --- |
| **Aceitos/min** | frames que passaram no CRC (o que vira aeronave) |
| **CRC ruins/min** | préambulos demodulados que falharam no CRC (**ruído**) |
| **Ruído (dB)** | piso de ruído medido pelo decoder (dBFS) |
| **Ganho (dB)** | ganho efetivo do tuner |

Uma recepção saudável tem centenas a milhares de aceitos/min e algumas centenas
de CRC ruins. Já **0 aceitos com milhões de CRC ruins** = o demodulador está
rodando sobre ruído: não há sinal ADS-B utilizável na entrada. Nesse caso o
problema é físico, não de software — verifique, nesta ordem:

1. **Alimentação**: `vcgencmd get_throttled` deve ser `0x0` e o `dmesg` não deve
trazer `Undervoltage detected!`. Fonte 5 V/2,5 A oficial e cabo curto.
2. **Antena**: conector SMA rosqueado até o fim; antena de 1090 MHz (ou fio de
   ~13,8 cm no pino central); afaste-a do Pi/HDMI (ruído do próprio Pi).
3. **Isolar o dongle**: teste o mesmo dongle + antena em outro computador
   (`rtl_test`, dump1090, SDR#). Se lá decodificar, o problema é o Pi
   (alimentação/USB); se não decodificar, é dongle ou antena.

Medindo com `rtl_sdr` em 1090 MHz: RMS ≈ 18/127 é ruído normal; RMS > 80 com
picos em 255 significa ADC saturado (ganho alto demais ou frente de entrada com
defeito).

Se o dongle **cai do barramento**, o journal mostra exatamente:

```text
cb transfer status: 1, canceling...
rtlsdr: rtlsdr_read_async returned unexpectedly, probably lost the USB device, bailing out
dump1090-fa.service: Main process exited, code=exited, status=1/FAILURE
```

A unit gerada usa `Restart=on-failure` + `RestartSec=5` + `StartLimitIntervalSec=0`,
então o serviço volta em poucos segundos e nunca desiste de tentar. Se episódios
assim forem frequentes **junto com `throttled=0x…5`**, o problema é a alimentação
(fonte/cabo), não o software.

Para confirmar que o RF está chegando, independentemente da interface:

```bash
ssh uirapuru@192.168.10.2 'grep -o "\"messages\" : [0-9]*" /run/dump1090-fa/aircraft.json'
```

`messages` deve crescer a cada segundo com antena conectada.
