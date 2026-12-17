# Crash recovery (watchdog)

O dongle RTL-SDR é instável: às vezes ele para de responder e só volta depois
de um **reset da porta USB**, mesmo com o cabo e a antena intactos. Pior: nesse
estado o `dump1090-fa` continua reportando `active` e simplesmente não decodifica
nada — o `systemctl status` mente.

Por isso o projeto instala um **watchdog que roda no próprio Raspberry Pi**,
como a unit `adsb-watchdog.service`. Ele não depende deste computador: continua
funcionando com o host de gerenciamento desligado.

## O que é verificado

A cada `RECOVERY_INTERVAL` segundos (padrão: 30 s):

| Verificação | Como |
| --- | --- |
| Dongle enumerado | `VID:PID` em `/sys/bus/usb/devices` (`RTLSDR_USB_IDS`) |
| Serviço ativo | `systemctl is-active dump1090-fa` |
| Amostras fluindo | `samples_processed` do último minuto em `/run/dump1090-fa/stats.json` ≥ `RECOVERY_DATA_MIN_SAMPLES`, com o arquivo reescrito há menos de `RECOVERY_STATS_MAX_AGE` s |

Logo após um restart o watchdog espera `RECOVERY_STARTUP_GRACE` segundos antes
de exigir dados, para não punir o tempo de inicialização do decodificador.

> **Por que amostras e não frames?** A porta Beast (30005) fica em silêncio
> quando não há aeronaves no alcance, e num local de tráfego escasso isso é o
> normal — exigir bytes ali fazia o watchdog reiniciar o receptor em falso
> positivo a cada ~2 min. O `samples_processed` do dump1090 conta as amostras de
> IQ lidas do USB, então cresce mesmo com o céu vazio e distingue "dongle vivo,
> nenhuma aeronave" de "dongle travado".
>
> O `stats.json` é reescrito **a cada ~60 s** e um minuto saudável sempre rende o
> mesmo valor nominal (taxa de amostragem × 60 s), portanto não dá para medir
> delta: o watchdog verifica o **nível** do último minuto e o **frescor** do
> arquivo (um decoder pendurado para de reescrevê-lo).
>
> `RECOVERY_DATA_SOURCE` escolhe a fonte: `auto` (padrão) usa o contador de
> amostras e cai para a porta Beast quando o `stats.json` não existe; `stats`
> usa só o contador; `port` mantém o comportamento antigo. O caminho do
> `stats.json` é derivado de `DUMP1090_JSON_PATH` (mesmo diretório).

## Escada de recuperação

Enquanto a falha persistir, o watchdog escala as ações:

1. `systemctl restart dump1090-fa` — até `RECOVERY_RESTART_ATTEMPTS` vezes;
2. **reset USB** do dongle — força o kernel a reenumerar o dispositivo;
3. **reboot do Pi** — apenas se `RECOVERY_ALLOW_REBOOT = true`, depois de
   `RECOVERY_REBOOT_AFTER` falhas consecutivas (padrão: 10).

Depois de um reset USB bem-sucedido o serviço é reiniciado (o dump1090 precisa
reabrir o dispositivo) e o orçamento de restarts é renovado.

## Como o reset USB funciona

`RECOVERY_USB_RESET_METHOD` aceita três valores:

### `authorized` (padrão)

Para cada caminho em `/sys/bus/usb/devices` com um VID:PID configurado:

```bash
echo 0 | sudo tee /sys/bus/usb/devices/1-1.4/authorized
sleep 1
echo 1 | sudo tee /sys/bus/usb/devices/1-1.4/authorized
```

Escrever `0` desliga as interfaces do dispositivo (ele continua enumerado, então
o caminho sysfs permanece e pode ser reativado). Escrever `1` religa, forçando
uma reenumeração limpa. Funciona sem instalar nada e **sem derrubar a rede** do
Pi — diferente de recarregar o controlador USB inteiro (que em Raspberry Pi 3
mata a Ethernet, pois ela é USB interna).

> **Limite no Raspberry Pi 3B+ (verificado neste equipamento, kernel 5.15):** o
> hub SMSC 2514 onboard não tem chaveamento de energia por porta (`uhubctl`
> retorna "no compatible hubs found"), não existe atributo `disable` por porta e
> a Ethernet (LAN7800) está no *mesmo* hub — logo `unbind`/`rebind` do hub ou do
> controlador derruba o SSH. Se o dongle **desaparecer** do barramento, a única
> recuperação automática viável é o reboot: use `RECOVERY_ALLOW_REBOOT = true`
> com `RECOVERY_REBOOT_AFTER` (ex.: 5–10) e garanta que o serviço volte no boot
> (`systemctl is-enabled dump1090-fa adsb-watchdog`).

### `uhubctl`

Ciclo de energia na porta, para hub com chaveamento por porta:

```ini
RECOVERY_USB_RESET_METHOD = "uhubctl"
RECOVERY_UHUBCTL_LOCATION = "1-1"   # localização do hub (uhubctl -l)
```

Requer `sudo apt install uhubctl`. É a única opção "em banda" quando o dongle
**desapareceu** do barramento (não há caminho sysfs para alternar).

### `none`

Nenhum reset USB. O watchdog fica só no restart do serviço.

> Se o dongle não estiver enumerado e o método for `authorized`, o watchdog
> registra `cannot USB-reset: dongle not enumerated` e mantém a tentativa no
> próximo ciclo — nesse caso só `uhubctl` ou o reboot resolvem.

## Instalação

Automática, junto com o restante da aplicação:

```bash
python -m src.main
```

O `WatchdogService` copia três arquivos e ativa a unit:

| Arquivo no Pi | Origem no repositório |
| --- | --- |
| `/usr/local/sbin/adsb-watchdog` | `src/pi/adsb_watchdog.py` |
| `/etc/adsb-watchdog.conf` | gerado a partir de `settings.toml` |
| `/etc/systemd/system/adsb-watchdog.service` | `src/recovery.py` |

Requer sudo sem senha (veja [Installation](installation.md)); sem isso o
`install()` aborta antes de escrever qualquer arquivo.

## Operação manual

```bash
# estado atual em JSON (exit 0 = saudável, 1 = com problema)
sudo adsb-watchdog --status --config /etc/adsb-watchdog.conf

# um ciclo de verificação + recuperação, útil para testar o reset
sudo adsb-watchdog --once --config /etc/adsb-watchdog.conf

# logs (uma linha por mudança de estado e por ação de recuperação)
sudo journalctl -u adsb-watchdog -f

# unit
sudo systemctl status adsb-watchdog
sudo systemctl restart adsb-watchdog
```

Exemplo de saída saudável:

```json
{"dongle": true, "service": "active", "data": true, "uptime": 3412.7,
 "healthy": true, "reason": "ok"}
```

Teste do reset sem esperar uma falha real:

```bash
# o dongle deve desaparecer e voltar em ~2 s
watch -n1 'lsusb | grep -i 0bda'
sudo adsb-watchdog --once --config /etc/adsb-watchdog.conf
```

## Configuração

Todas as chaves ficam em `settings.toml` e são renderizadas para
`/etc/adsb-watchdog.conf` na instalação:

| Chave | Padrão | Descrição |
| --- | --- | --- |
| `RECOVERY_ENABLED` | `true` | Instala/atualiza o watchdog no Pi |
| `RECOVERY_INTERVAL` | `30` | Segundos entre verificações |
| `RECOVERY_DATA_TIMEOUT` | `10` | Janela de observação (amostras ou porta Beast) |
| `RECOVERY_DATA_SOURCE` | `auto` | `auto`, `stats` (amostras) ou `port` (Beast) |
| `RECOVERY_DATA_MIN_SAMPLES` | `1000000` | Mínimo de amostras no último minuto |
| `RECOVERY_STATS_MAX_AGE` | `180` | Idade máxima (s) do `stats.json` |
| `RECOVERY_DATA_STARTUP_GRACE` | `150` | Carência do teste de amostras (1ª janela leva ~60 s) |
| `RECOVERY_DATA_EMPTY_CHECKS` | `3` | Janelas sem amostras seguidas antes de agir |
| `RECOVERY_STARTUP_GRACE` | `25` | Carência após o serviço subir |
| `RECOVERY_RESTART_ATTEMPTS` | `2` | Restarts antes de partir para o USB |
| `RECOVERY_USB_RESET_METHOD` | `authorized` | `authorized`, `uhubctl` ou `none` |
| `RECOVERY_UHUBCTL_LOCATION` | `""` | Localização do hub para `uhubctl -l` |
| `RECOVERY_SETTLE` | `15` | Espera após uma ação de recuperação |
| `RECOVERY_ALLOW_REBOOT` | `false` | Permite reboot como último recurso |
| `RECOVERY_REBOOT_AFTER` | `10` | Falhas consecutivas antes do reboot |
| `RTLSDR_USB_IDS` | `0bda:2832,...` | VID:PID do dongle (aceita vários) |

Para aplicar mudanças: rode `python -m src.main` novamente (o `install()` é
idempotente e reinicia a unit) ou edite `/etc/adsb-watchdog.conf` e
`sudo systemctl restart adsb-watchdog`.

## Diagnóstico

```bash
# o unit está ativo?
systemctl is-active adsb-watchdog

# o watchdog vê o dongle?
sudo adsb-watchdog --status --config /etc/adsb-watchdog.conf | python3 -m json.tool

# VID:PID real do dongle (compare com RTLSDR_USB_IDS)
for d in /sys/bus/usb/devices/*; do
  [ -r "$d/idVendor" ] && echo "$d $(cat $d/idVendor):$(cat $d/idProduct)"
done

# logs do watchdog e do serviço
sudo journalctl -u adsb-watchdog -n 50 --no-pager
sudo journalctl -u dump1090-fa -n 50 --no-pager
```

Sintomas comuns:

| Log | Causa provável |
| --- | --- |
| `RTL-SDR dongle not enumerated` | cabo/energia ou dongle travado fora do barramento → use `uhubctl` ou reboot |
| `service is active but no data in N consecutive checks` | o SDR parou de entregar amostras (dongle travado mas enumerado) → o reset `authorized` resolve |
| `only N samples_processed in the last minute` | o dongle parou de entregar amostras → reset `authorized` resolve |
| `stats file ... is Ns old` | o dump1090 pendurou e parou de reescrever o `stats.json` |
| `cannot USB-reset: dongle not enumerated` | método `authorized` sem dispositivo presente |
| `sudo: a password is required` | instalação sem NOPASSWD (veja Installation) |
