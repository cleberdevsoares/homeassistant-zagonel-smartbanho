# Zagonel Smart Banho para Home Assistant

Integração para o chuveiro **Zagonel Smart Banho (Ducali)**. Usa a mesma conta do aplicativo Smart Banho: você informa e-mail e senha e o chuveiro aparece automaticamente no Home Assistant, com telemetria em tempo real, histórico de banhos e controles.

> Projeto independente, sem vínculo com a Zagonel.

## O que ela traz

**Tempo real** (via nuvem da Zagonel, atualizado a cada 15 s mesmo em standby):

- Chuveiro ligado / desligado e status de conexão com a nuvem
- Temperatura da água, de entrada e alvo
- Vazão (L/min), potência (W), tensão (V) e sinal Wi-Fi (dBm)

**Banhos** (histórico da conta):

- Último banho: início, duração, água, energia, custo, temperatura média, vazão e potência médias
- Hoje e no mês: número de banhos, água, energia, custo (na moeda do Home Assistant) e tempo total
- Energia e água do mês prontas para o **painel de Energia**

**Controles**:

- **Cor fixa do LED** (em *Configuração*): ligar ou escolher uma cor ativa o modo fixo; desligar retorna ao último modo dinâmico (potência ou temperatura). Fica sempre disponível — alterações feitas com o chuveiro ligado entram na fila e são aplicadas automaticamente logo após o fim do banho
- **Morador do banho** *(seletor, quando moradores estão configurados)*: indica ou altera o morador antes (até 10 min), durante ou após o banho
- **Controles de configuração** *(indisponíveis enquanto a água corre, limitação do firmware do aparelho)*:
  - Temperatura da Definição 1 a 4
  - Modo de controle (manual / automático)
  - Modo do LED (pela potência / pela temperatura / cor fixa)
  - Volume do som
  - Controle dos pais (modo e limite de tempo)

O custo é calculado com os preços de água e energia cadastrados no aplicativo Smart Banho.

## Instalação (HACS)

Requer **Home Assistant 2024.11.0+**.

1. HACS → menu ⋮ → **Repositórios personalizados**
2. Cole a URL deste repositório e escolha o tipo **Integração**
3. Procure **Zagonel Smart Banho** no HACS e instale
4. Reinicie o Home Assistant
5. **Configurações → Dispositivos e serviços → Adicionar integração → Zagonel Smart Banho**
6. Informe o e-mail e a senha do app Smart Banho

> Se você usava a integração antiga `homeassistant-zagonel`, remova-a: ela aponta para um servidor que a Zagonel desativou.

## Opções, moradores e banco de dados (opcional)

Em **Configurações → Dispositivos e serviços → Zagonel Smart Banho → Configurar** você pode ajustar:

- **Potência em 220V (W)** e **Potência em 127V (W)**: padrões `7500 W` e `5500 W` (útil caso seu modelo tenha outra potência nominal).
- **Moradores** *(opcional)*: nomes separados por vírgula (ex.: `Cleber, Fernanda, Caio, Bia`). `"Visitante"` é adicionado automaticamente.
- **Banco MariaDB/MySQL** *(opcional)*: servidor, porta, banco, usuário e senha. A integração cria a tabela `banhos` e grava cada banho com morador e humor. Se o banco ficar indisponível, os registros ficam em fila local e são sincronizados quando ele voltar.

Também é possível alterar e-mail/senha sem remover a integração via **Reconfigurar**, e baixar dados sanitizados de suporte em **Baixar diagnóstico** (na página da integração ou do dispositivo).

O banco grava todos os banhos mesmo sem moradores cadastrados (como `"Não identificado"`). Com moradores cadastrados, ficam disponíveis o seletor **Morador do banho**, o sensor **Morador do último banho** e — com o banco configurado — os sensores mensais **por morador** (banhos, tempo, água, energia e custo).

Além do seletor **Morador do banho**, você pode usar a ação `zagonel_smartbanho.definir_morador` em automações:

```yaml
action: zagonel_smartbanho.definir_morador
data:
  morador: Cleber
  humor: bom
```

Antes (até 10 min) ou durante o banho, o valor fica reservado e é gravado quando o banho chega da nuvem. Com o chuveiro desligado, corrige o último banho (ou um banho específico informando `banho_id`).

## Histórico de banhos e painel de Energia

A integração grava água (L), energia (kWh) e custo de cada banho nas **estatísticas de longo prazo do Home Assistant**, hora a hora, sem precisar de banco de dados. Para exibir no **painel de Energia** (**Configurações → Painéis → Energia**):

- **Consumo de água → Adicionar fonte de água:** escolha **"<chuveiro> água dos banhos"**.
- **Dispositivos individuais → Adicionar dispositivo:** escolha **"<chuveiro> energia dos banhos"**.

Para importar **todos os banhos antigos** guardados na nuvem da Zagonel, execute uma vez em **Ferramentas para desenvolvedores → Ações**:

```yaml
action: zagonel_smartbanho.importar_historico
```

A importação roda em segundo plano e envia uma notificação ao concluir. Com cerca de 2.000 banhos leva em torno de 15 a 20 minutos e pode ser executada novamente sem duplicar registros. Com o banco configurado, os banhos antigos também são gravados como `"Não identificado"`.

## Automações

Use a entidade **Chuveiro ligado** ou os eventos:

| Evento | Quando | Dados |
|---|---|---|
| `zagonel_smartbanho_banho_iniciado` | a água começa a correr | `chuveiro`, `temperatura_alvo_c` |
| `zagonel_smartbanho_banho_finalizado` | o banho é registrado na nuvem (pode levar de ~1 a ~10 min após desligar) | `duracao_s`, `agua_l`, `energia_kwh`, `custo`, `temperatura_c`, ... |

Exemplo — avisar quando o banho passar de 10 minutos:

```yaml
automation:
  - alias: Banho longo
    triggers:
      - trigger: state
        entity_id: binary_sensor.ducali_chuveiro_ligado
        to: "on"
        for: "00:10:00"
    actions:
      - action: notify.notify
        data:
          message: "O banho já passou de 10 minutos"
```

Exemplo — notificar o custo de cada banho:

```yaml
automation:
  - alias: Custo do banho
    triggers:
      - trigger: event
        event_type: zagonel_smartbanho_banho_finalizado
    actions:
      - action: notify.notify
        data:
          message: >
            Banho de {{ (trigger.event.data.duracao_s / 60) | round(1) }} min,
            {{ trigger.event.data.agua_l }} L, R$ {{ trigger.event.data.custo }}
```

## Observações

- **Comunicação em nuvem:** o firmware do chuveiro conecta-se exclusivamente à nuvem da Zagonel via TLS com CA privada, não havendo API local disponível.
- **Polling e detecção de fim de banho:** a integração consulta `getStatus` a cada 15 s (mesmo em standby) e `getChars` a cada 60 s fora do banho. O início do banho é detectado em até ~15 s e o encerramento logo após o fechamento do registro (com timeout de segurança de 90 s caso haja perda de pacotes). Como o firmware pode segurar o envio da medição para a nuvem por 5 a 9 minutos (janela de pausa), a integração verifica novos banhos progressivamente até 10 min após o desligamento e cancela as consultas extras assim que o registro chega.
- **Controles durante o banho:** o firmware ignora alterações enquanto a água corre. Apenas **Morador do banho** e **Cor fixa do LED** (que enfileira a mudança para o fim do banho) permanecem disponíveis durante o uso.
- **Idiomas:** os nomes das entidades seguem o idioma configurado no Home Assistant (`pt-BR` e `en`).
