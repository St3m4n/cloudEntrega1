# Pedidos360

Plataforma cloud-native para la gestión de pedidos y despacho de una red de PyMEs (panaderías y cafés). Permite tomar pedidos web, administrar stock, coordinar despachos, notificar a clientes y cocina, generar reportes de ventas en tiempo real y auditar eventos de negocio.

- Login corporativo con **Microsoft Entra ID** (OAuth 2.0 / OpenID Connect) y autorización por rol: Admin, Operator, Customer y Auditor.
- Microservicios **Spring Boot** detrás de **AWS API Gateway** protegido con el JWT emitido por Entra ID.
- Despliegue en **AWS EC2 con Docker Compose**, base de datos **Oracle en RDS**.
- Mensajería asíncrona con **RabbitMQ** (comandos) y streaming con **Kafka + ZooKeeper** (eventos para analítica y auditoría).

## Arquitectura

```mermaid
flowchart LR
    U([Usuario]) -->|HTTPS| GW
    U -. login MSAL .-> ENTRA[Microsoft Entra ID<br/>tenant + app roles]

    subgraph AWS["AWS · us-east-1"]
        GW["API Gateway HTTP API<br/>JWT Authorizer en /api/*"] --> LINK[VPC Link] --> ALB[ALB interno]

        subgraph APPS["ec2-apps · Docker Compose"]
            WEB["web<br/>React + nginx"]
            BFF[ms-pedidos360-bff]
            ORD[orders]
            CAT[catalog]
            AUD[audit]
            REP[report]
            NOT[notify]
            RADM[rabbit-admin]
            KADM[kafka-admin]
            MAIL[Mailpit]
        end

        subgraph MQ["ec2-mq · clúster RabbitMQ"]
            R1[(rabbit1)] --- R2[(rabbit2)]
        end

        subgraph KAFKA["ec2-kafka · clúster Kafka"]
            ZK[ZooKeeper x3] --- KB[(Broker x3)]
            KUI[Kafka UI]
        end

        RDS[(RDS Oracle<br/>4 esquemas)]
    end

    ALB -->|/*| WEB
    ALB -->|/api/*| BFF
    BFF --> ORD & CAT & AUD & REP & RADM & KADM
    ORD -->|reserva stock| CAT
    ORD -->|comandos| MQ
    MQ -->|email · kitchen · invoice| NOT
    NOT --> MAIL
    ORD -->|orders.events · audit.timeline| KAFKA
    KAFKA --> AUD & REP
    ORD & CAT & AUD & REP --> RDS
    GW -. valida JWT .-> ENTRA
```

**Flujo de una petición:** el front obtiene un access token de Entra (MSAL) y llama a `/api/*` con `Authorization: Bearer`. API Gateway valida el JWT (issuer, audiencia y scope) y lo envía por VPC Link al ALB interno, que lo enruta al BFF. El BFF reenvía el token a cada microservicio, que vuelve a validarlo y controla el rol por endpoint. El front se sirve desde el mismo Gateway (`/`), así que front y API comparten dominio HTTPS.

| Instancia | Componentes | Puertos (red privada) |
|---|---|---|
| `ec2-apps` (t3.large) | 8 microservicios, front (nginx) y Mailpit | 8080 BFF, 8081 web |
| `ec2-mq` (t3.small) | Clúster RabbitMQ de 2 nodos con Management UI | 5672-5673 AMQP, 15672 management |
| `ec2-kafka` (t3.medium) | 3 ZooKeeper, 3 brokers Kafka y Kafka UI | 9092-9094 Kafka, 8090 UI |
| RDS (db.t3.medium) | Oracle SE2, un esquema por servicio | 1521 |

Las EC2 están en subredes privadas sin IP pública ni SSH; se administran con AWS Systems Manager (SSM). Los Security Groups solo abren los puertos indicados entre componentes. La única entrada pública es API Gateway.

## Stack tecnológico

| Capa | Tecnologías |
|---|---|
| Frontend | React 19, TypeScript, Vite, React Router, MSAL Browser/React, nginx |
| Backend | Java 21, Spring Boot 3.5, Spring Security (OAuth2 Resource Server), Spring Data JPA, Spring AMQP, Spring for Apache Kafka, springdoc OpenAPI (Swagger) |
| Identidad | Microsoft Entra ID: App Registrations (SPA y API), App roles, scope `access_as_user` |
| Mensajería | RabbitMQ 4.1 (colas quorum), Apache Kafka 7.7 (Confluent) con ZooKeeper, Kafka UI |
| Base de datos | Oracle en Amazon RDS |
| Infraestructura AWS | CloudFormation, EC2, VPC (subredes privadas + NAT), ALB, API Gateway HTTP API, VPC Link, ECR, SSM Parameter Store / Run Command |
| Contenedores | Docker, Docker Compose (un compose por VM) |
| Correo de prueba | Mailpit (SMTP interno) |

## Microservicios

| Servicio | Puerto | Responsabilidad | Ruta |
|---|---:|---|---|
| ms-pedidos360-bff | 8080 | Entrada del Gateway, perfil del usuario y proxy con JWT | `/api/*` |
| ms-pedidos360-catalog | 8082 | CRUD de productos, precios y stock; reservas idempotentes | `/api/catalog/*` |
| ms-pedidos360-orders | 8083 | Pedidos y estados, coordinación de stock, outbox hacia Kafka y RabbitMQ | `/api/orders/*` |
| ms-pedidos360-audit | 8084 | Consume `audit.timeline` y expone el timeline (solo lectura) | `/api/audit/*` |
| ms-pedidos360-report | 8085 | Consume `orders.events`; KPIs, ventas por hora, lead time, top productos | `/api/report/*` |
| ms-pedidos360-notify | 8086 | Consume RabbitMQ: email, tickets de cocina (JSON) y comprobantes PDF | no público |
| ms-pedidos360-rabbit-admin | 8087 | Administra colas, exchanges y bindings (Admin) | `/api/admin/rabbit/*` |
| ms-pedidos360-kafka-admin | 8088 | Administra tópicos, particiones, configuración y consumer groups (Admin) | `/api/admin/kafka/*` |

Cada servicio publica su OpenAPI en `/v3/api-docs` y Swagger UI en `/swagger-ui/index.html` (requieren token Admin). Los contratos HTTP y de eventos están en [infra/docs/CONTRATOS.md](infra/docs/CONTRATOS.md).

**Estados del pedido:** `CREADO → ACEPTADO → EN_PREPARACION → DESPACHADO → ENTREGADO`, o `CANCELADO` hasta la preparación. El stock se descuenta al aceptar y se devuelve al cancelar. No se puede despachar sin aceptar.

**Roles:**

| Rol | Permisos |
|---|---|
| Admin | Todo: catálogo, pedidos, reportes, auditoría y administración de RabbitMQ y Kafka |
| Operator | Crear pedidos, cambiar estados, ver catálogo |
| Customer | Crear y ver sus propios pedidos |
| Auditor | Auditoría (solo lectura) |

## Mensajería

### RabbitMQ: comandos

Clúster de dos nodos (`rabbit1`, `rabbit2`) formado con `classic_config` ([infra/mq/rabbitmq.conf](infra/mq/rabbitmq.conf)). Las colas son quorum, replicadas en ambos nodos. ACK/NACK manual, envelope común (`type`, `eventId`, `timestamp`, `traceId`, `correlationId`) e idempotencia por mensaje.

| Cola | Propósito | DLQ |
|---|---|---|
| `q.cmd.email` | Correo al cliente con el estado del pedido | `q.cmd.email.dlq` |
| `q.cmd.kitchen` | Ticket para cocina | `q.cmd.kitchen.dlq` |
| `q.cmd.invoice` | Comprobante PDF | `q.cmd.invoice.dlq` |

| Exchange | Tipo | Bindings |
|---|---|---|
| `cmd.direct` | direct | `email.send`, `kitchen.ticket`, `invoice.gen` |
| `cmd.topic` | topic | `email.#`, `kitchen.#`, `invoice.#` |
| `cmd.dead.dlx` | direct | DLQ de cada cola |

### Kafka: eventos

Tres brokers con un ensemble de tres ZooKeeper. Productor con `acks=all` e idempotencia; consumidores `@KafkaListener` con un grupo por servicio, concurrencia 3 y Dead Letter Topic por consumidor.

| Tópico | Particiones / réplicas | Política | Retención | Productor → consumidor |
|---|---|---|---|---|
| `orders.events` | 3 / 3 | delete | 7 días | orders → report |
| `audit.timeline` | 3 / 3 | compact,delete | 30 días | orders → audit |
| `orders.events.ms-pedidos360-report.DLT` | 3 / 3 | delete | 14 días | report (errores) |
| `audit.timeline.ms-pedidos360-audit.DLT` | 3 / 3 | delete | 14 días | audit (errores) |

`min.insync.replicas=2`: el clúster sigue aceptando escrituras con un broker caído.

## Estructura del repositorio

```text
backend/                     Microservicios Spring Boot (Maven multi-módulo) y biblioteca common
frontend-pedidos360/         Front React + MSAL; Dockerfile y nginx.conf para la imagen web
infra/
  apps/compose.yml           ec2-apps: microservicios, web y Mailpit
  mq/compose.yml             ec2-mq: clúster RabbitMQ (rabbitmq.conf)
  kafka/compose.yml          ec2-kafka: ZooKeeper, brokers, creación de tópicos y Kafka UI
  local/compose.yml          Todo en un equipo, para desarrollo
  aws/cloudformation*.json   Infraestructura AWS (estándar y variante Learner Lab)
  db/                        Esquema Oracle
  docs/CONTRATOS.md          Contratos HTTP y de eventos
scripts/                     Generación de infraestructura, publicación de imágenes y despliegue por SSM
```

Los archivos de `infra/` se generan con `scripts/create_infra.py` y `scripts/create_lab_template.py`; para cambiarlos, editar los scripts y volver a ejecutarlos.

## Despliegue en AWS

Se despliega con CloudFormation y SSM, sin SSH. Los secretos se generan en `tmp/lab/` (ignorado por Git) y se entregan a las EC2 mediante un SecureString de Parameter Store.

### Requisitos

- AWS CLI v2 y [Session Manager Plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html).
- Docker Desktop con contenedores Linux.
- Python 3 con boto3: `python -m pip install --target tmp/awsdeps boto3`.
- Node 22 y Java 21 solo para desarrollo local.
- En Entra ID: una App Registration SPA y una de API con el scope `access_as_user` y los App roles `Admin`, `Operator`, `Customer` y `Auditor` asignados a los usuarios.

### 1. Credenciales y parámetros

Configurar el perfil `pedidos360` con las credenciales de la cuenta (en Learner Lab: AWS Details; incluyen session token):

```powershell
aws configure --profile pedidos360
aws configure set aws_session_token '<SESSION_TOKEN>' --profile pedidos360
aws sts get-caller-identity --profile pedidos360 --region us-east-1
```

Copiar la ficha de entrada y completar VPC, subred pública (con ruta al Internet Gateway), dos CIDR privados libres, los IDs de Entra y el tag de imágenes:

```powershell
New-Item -ItemType Directory -Force tmp/lab | Out-Null
Copy-Item infra/aws/deployment-inputs.example.json tmp/lab/inputs.json
notepad tmp/lab/inputs.json
python scripts/prepare_lab_parameters.py --inputs tmp/lab/inputs.json
```

`prepare_lab_parameters.py` genera las contraseñas (`tmp/lab/runtime.json`) y los parámetros de CloudFormation (`tmp/lab/parameters.json`). No subir ni compartir esos archivos.

### 2. Imágenes en ECR

Construye los ocho servicios y la imagen `web` del front, y los publica en ECR (crea los repositorios si no existen). El tag debe coincidir con `lab.imageTag` de `inputs.json`.

```powershell
$accountId = aws sts get-caller-identity --profile pedidos360 --query Account --output text
$env:AWS_PROFILE = 'pedidos360'
.\scripts\publish-images.ps1 -AccountId $accountId -Region us-east-1 -Tag <TAG>
```

### 3. Infraestructura

```powershell
aws cloudformation create-stack --stack-name pedidos360-lab --template-body file://infra/aws/cloudformation-lab.json --parameters file://tmp/lab/parameters.json --profile pedidos360 --region us-east-1
aws cloudformation wait stack-create-complete --stack-name pedidos360-lab --profile pedidos360 --region us-east-1
```

Crea subredes privadas y NAT, tres EC2, RDS Oracle, ALB interno, VPC Link y API Gateway con el JWT Authorizer. RDS tarda entre 20 y 40 minutos. Fuera de Learner Lab usar `cloudformation.json`, que recibe subredes privadas existentes y crea su propio rol de EC2.

### 4. Servicios

```powershell
python scripts/deploy_lab.py prepare
python scripts/deploy_lab.py deploy --service mq
python scripts/deploy_lab.py deploy --service kafka
python scripts/deploy_lab.py deploy --service init-db
python scripts/deploy_lab.py deploy --service apps
```

Cada `deploy` devuelve un `commandId`; revisar que termine en `Success` antes del siguiente:

```powershell
python scripts/deploy_lab.py result --service <mq|kafka|init-db|apps> --command-id <ID>
```

`prepare` guarda los outputs del stack y el estado en Parameter Store. `init-db` crea los cuatro esquemas Oracle. Con `prepare --brokers-only` se pueden desplegar mq y kafka mientras RDS sigue creándose.

### 5. Front y Entra ID

El front queda publicado en el output `WebUrl` (la URL de API Gateway). Registrar `<WebUrl>redirect.html` como redirect URI de tipo **Single-page application** en la App Registration del front. La URL cambia si se vuelve a crear el stack.

```powershell
aws cloudformation describe-stacks --stack-name pedidos360-lab --profile pedidos360 --region us-east-1 --query "Stacks[0].Outputs[?OutputKey=='WebUrl'].OutputValue" --output text
```

### 6. Verificación

```powershell
python scripts/deploy_lab.py command --service apps --command "cd /opt/pedidos360/apps; docker compose --env-file .env ps; curl -fsS http://localhost:8080/actuator/health"
python scripts/deploy_lab.py command --service mq --command "cd /opt/pedidos360/mq; docker compose --env-file .env exec -T rabbit1 rabbitmqctl cluster_status"
python scripts/deploy_lab.py command --service kafka --command "cd /opt/pedidos360/kafka; docker compose ps -a"
```

Una llamada a `<WebUrl>api/orders` sin token debe responder 401. Con tokens reales de los tres roles en `P360_ADMIN_TOKEN`, `P360_OPERATOR_TOKEN` y `P360_CUSTOMER_TOKEN` se puede ejecutar la prueba de humo:

```powershell
.\scripts\smoke.ps1 -BaseUrl <ApiUrl> -ExpectedKafkaBrokers 3
```

### Paneles privados (túneles SSM)

Kafka UI, RabbitMQ Management, Mailpit y Oracle no son públicos. Se accede con port forwarding de SSM; los IDs de instancia y las IPs están en `tmp/lab/runtime.json`.

```powershell
# Kafka UI -> http://localhost:8090
aws ssm start-session --target <ID_EC2_KAFKA> --document-name AWS-StartPortForwardingSession --parameters '{"portNumber":["8090"],"localPortNumber":["8090"]}' --profile pedidos360 --region us-east-1
# RabbitMQ Management -> http://localhost:15672 (usuario pedidos360, clave rabbitPassword)
aws ssm start-session --target <ID_EC2_MQ> --document-name AWS-StartPortForwardingSessionToRemoteHost --parameters '{"host":["<IP_PRIVADA_MQ>"],"portNumber":["15672"],"localPortNumber":["15672"]}' --profile pedidos360 --region us-east-1
# Mailpit -> http://localhost:8025
aws ssm start-session --target <ID_EC2_APPS> --document-name AWS-StartPortForwardingSession --parameters '{"portNumber":["8025"],"localPortNumber":["8025"]}' --profile pedidos360 --region us-east-1
# Oracle -> localhost:15210, service P360, usuarios P360_<ESQUEMA>
aws ssm start-session --target <ID_EC2_APPS> --document-name AWS-StartPortForwardingSessionToRemoteHost --parameters '{"host":["<ORACLE_ENDPOINT>"],"portNumber":["1521"],"localPortNumber":["15210"]}' --profile pedidos360 --region us-east-1
```

### Eliminar el entorno

EC2, RDS, NAT y ALB generan costo mientras existan, incluso con el laboratorio cerrado. Para eliminarlos:

```powershell
aws cloudformation delete-stack --stack-name pedidos360-lab --profile pedidos360 --region us-east-1
aws cloudformation wait stack-delete-complete --stack-name pedidos360-lab --profile pedidos360 --region us-east-1
aws ssm delete-parameter --name /pedidos360/lab/runtime --profile pedidos360 --region us-east-1
```

Los repositorios de ECR se conservan para volver a levantar el entorno sin reconstruir las imágenes.

## Desarrollo local

Requiere Docker con unos 10-12 GB de memoria libre.

```powershell
Copy-Item infra/local/.env.example infra/local/.env   # completar issuer, audiencia y contraseñas locales
docker compose --env-file infra/local/.env -f infra/local/compose.yml up -d --build
```

Levanta los ocho servicios, Oracle Database Free (los cuatro esquemas `P360_*` en `localhost:1522/FREEPDB1`, creados por `infra/db/local-init`), el clúster RabbitMQ de dos nodos, los tres ZooKeeper, los tres brokers Kafka, Kafka UI y Mailpit.

| Panel | URL |
|---|---|
| BFF | http://localhost:8080 (o el `BFF_HOST_PORT` elegido) |
| RabbitMQ Management | http://localhost:15672 y http://localhost:15673 |
| Kafka UI | http://localhost:8090 |
| Mailpit | http://localhost:8025 |

Para el front:

```powershell
cd frontend-pedidos360
Copy-Item .env.example .env.local   # IDs de Entra y VITE_BFF_BASE_URL=http://localhost:<BFF_HOST_PORT>
npm ci
npm run dev
```

Pruebas del backend: `cd backend; .\mvnw.cmd -B -ntp verify` (usan H2 en modo Oracle y mocks de los brokers).
