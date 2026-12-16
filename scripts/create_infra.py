"""Generate the deployment: three EC2, grouped apps plus the React front (nginx), a two-node RabbitMQ cluster and a three-broker Kafka cluster with a three-node ZooKeeper ensemble."""
from pathlib import Path
import json
root=Path(__file__).resolve().parents[1]
def write(path,data):
    p=root/path;p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(data,indent=2)+'\n' if isinstance(data,dict) else data,encoding='utf-8')

# Clúster RabbitMQ de dos nodos: comparten la cookie de Erlang y se descubren con classic_config.
# Las colas son quorum con tamaño 2 (RABBIT_QUORUM_SIZE), así que cada cola queda replicada en ambos nodos.
RABBIT_NODES=(1,2)
mq={'services':{},'volumes':{}}
for i in RABBIT_NODES:
    mq['volumes'][f'rabbit{i}']={}
    mq['services'][f'rabbit{i}']={'image':'rabbitmq:4.1-management','hostname':f'rabbit{i}','restart':'unless-stopped','environment':{'RABBITMQ_NODENAME':f'rabbit@rabbit{i}','RABBITMQ_ERLANG_COOKIE':'${RABBIT_COOKIE:?set RABBIT_COOKIE}','RABBITMQ_DEFAULT_USER':'${RABBIT_USER:-pedidos360}','RABBITMQ_DEFAULT_PASS':'${RABBIT_PASSWORD:?set RABBIT_PASSWORD}'},'volumes':[f'rabbit{i}:/var/lib/rabbitmq','./rabbitmq.conf:/etc/rabbitmq/conf.d/20-cluster.conf:ro'],'healthcheck':{'test':['CMD','rabbitmq-diagnostics','-q','ping'],'interval':'10s','timeout':'10s','retries':12}}
    mq['services'][f'rabbit{i}']['ports']=[f'{5672+i-1}:5672',f'${{MANAGEMENT_BIND:-127.0.0.1}}:{15672+i-1}:15672']
mq['services']['rabbit2']['depends_on']={'rabbit1':{'condition':'service_healthy'}}
write('infra/mq/compose.yml',mq)
write('infra/mq/rabbitmq.conf','\n'.join(['# Formación del clúster: cada nodo conoce a los demás y se une al arrancar.',
    'cluster_formation.peer_discovery_backend = classic_config',
    *[f'cluster_formation.classic_config.nodes.{i} = rabbit@rabbit{i}' for i in RABBIT_NODES],
    f'cluster_formation.target_cluster_size_hint = {len(RABBIT_NODES)}',
    # Con dos nodos ninguno tiene mayoría: autoheal evita que una partición pause el clúster completo.
    'cluster_partition_handling = autoheal',
    'default_queue_type = quorum','']))

kafka={'services':{},'volumes':{}}
BROKERS=(1,2,3)
ZOOKEEPERS=(1,2,3)
bootstrap=','.join(f'kafka{i}:29092' for i in BROKERS)
zk_connect=','.join(f'zk{i}:2181' for i in ZOOKEEPERS)
# Ensemble de 3 ZooKeeper: mantiene quorum (2 de 3) si cae un nodo.
for i in ZOOKEEPERS:
    kafka['volumes'][f'zk{i}-data']={};kafka['volumes'][f'zk{i}-log']={}
    kafka['services'][f'zk{i}']={'image':'confluentinc/cp-zookeeper:7.7.1','hostname':f'zk{i}','restart':'unless-stopped','environment':{'ZOOKEEPER_SERVER_ID':str(i),'ZOOKEEPER_CLIENT_PORT':'2181','ZOOKEEPER_TICK_TIME':'2000','ZOOKEEPER_INIT_LIMIT':'10','ZOOKEEPER_SYNC_LIMIT':'5','ZOOKEEPER_SERVERS':';'.join(f'zk{j}:2888:3888' for j in ZOOKEEPERS),'KAFKA_HEAP_OPTS':'-Xms96m -Xmx192m'},'volumes':[f'zk{i}-data:/var/lib/zookeeper/data',f'zk{i}-log:/var/lib/zookeeper/log']}
# Tres brokers: replicación 3 y min.insync.replicas 2; con acks=all el clúster tolera la caída de un broker.
for i in BROKERS:
    kafka['volumes'][f'kafka{i}']={}
    port=9091+i
    kafka['services'][f'kafka{i}']={'image':'confluentinc/cp-kafka:7.7.1','hostname':f'kafka{i}','restart':'unless-stopped','depends_on':[f'zk{j}' for j in ZOOKEEPERS],'ports':[f'{port}:{port}'],'environment':{'KAFKA_BROKER_ID':str(i),'KAFKA_ZOOKEEPER_CONNECT':zk_connect,'KAFKA_LISTENERS':f'INTERNAL://0.0.0.0:29092,EXTERNAL://0.0.0.0:{port}','KAFKA_ADVERTISED_LISTENERS':f'INTERNAL://kafka{i}:29092,EXTERNAL://${{KAFKA_HOST:-localhost}}:{port}','KAFKA_LISTENER_SECURITY_PROTOCOL_MAP':'INTERNAL:PLAINTEXT,EXTERNAL:PLAINTEXT','KAFKA_INTER_BROKER_LISTENER_NAME':'INTERNAL','KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR':'3','KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR':'3','KAFKA_TRANSACTION_STATE_LOG_MIN_ISR':'2','KAFKA_DEFAULT_REPLICATION_FACTOR':'3','KAFKA_MIN_INSYNC_REPLICAS':'2','KAFKA_AUTO_CREATE_TOPICS_ENABLE':'false','KAFKA_HEAP_OPTS':'-Xms256m -Xmx512m'},'volumes':[f'kafka{i}:/var/lib/kafka/data'],'healthcheck':{'test':['CMD','kafka-topics','--bootstrap-server','localhost:29092','--list'],'interval':'15s','timeout':'10s','retries':20}}
topics=[('orders.events','delete',604800000),('audit.timeline','compact,delete',2592000000),('orders.events.ms-pedidos360-report.DLT','delete',1209600000),('audit.timeline.ms-pedidos360-audit.DLT','delete',1209600000)]
commands=['set -e']
for topic,policy,retention in topics:
    commands.append(f'kafka-topics --bootstrap-server {bootstrap} --create --if-not-exists --topic {topic} --partitions 3 --replication-factor 3 --config cleanup.policy={policy} --config retention.ms={retention} --config min.insync.replicas=2')
commands.append(f'kafka-topics --bootstrap-server {bootstrap} --describe')
kafka['services']['init-topics']={'image':'confluentinc/cp-kafka:7.7.1','depends_on':{f'kafka{i}':{'condition':'service_healthy'} for i in BROKERS},'entrypoint':['/bin/bash','-c'],'command':[chr(10).join(commands)],'restart':'no'}
kafka['services']['kafka-ui']={'image':'provectuslabs/kafka-ui:v0.7.2','restart':'unless-stopped','ports':['127.0.0.1:8090:8080'],'environment':{'KAFKA_CLUSTERS_0_NAME':'pedidos360','KAFKA_CLUSTERS_0_BOOTSTRAPSERVERS':bootstrap,'KAFKA_CLUSTERS_0_ZOOKEEPER':zk_connect},'depends_on':[f'kafka{i}' for i in BROKERS]}
write('infra/kafka/compose.yml',kafka)

services=[('bff',8080),('catalog',8082),('orders',8083),('audit',8084),('report',8085),('notify',8086),('rabbit-admin',8087),('kafka-admin',8088)]
local={'services':{},'volumes':{}}
for name,port in services:
    module='ms-pedidos360-'+name
    environment={'ENTRA_ISSUER_URI':'${ENTRA_ISSUER_URI:?set issuer}','ENTRA_AUDIENCE':'${ENTRA_AUDIENCE:?set audience}','RABBIT_ADDRESSES':'host.docker.internal:5672','RABBIT_USER':'${RABBIT_USER:-pedidos360}','RABBIT_PASSWORD':'${RABBIT_PASSWORD:?set password}','KAFKA_BOOTSTRAP_SERVERS':'host.docker.internal:9092','CATALOG_URL':'http://catalog:8082','ORDERS_URL':'http://orders:8083','AUDIT_URL':'http://audit:8084','REPORT_URL':'http://report:8085','RABBIT_ADMIN_URL':'http://rabbit-admin:8087','KAFKA_ADMIN_URL':'http://kafka-admin:8088','RABBIT_MANAGEMENT_URL':'http://host.docker.internal:15672','SMTP_HOST':'mailpit','CORS_ORIGINS':'${CORS_ORIGINS:-http://localhost:5173}'}
    local['services'][name]={'build':{'context':'../..','dockerfile':'backend/Dockerfile','args':{'SERVICE':module}},'image':f'pedidos360/{name}:1.0.0','restart':'unless-stopped','environment':environment,'ports':[f'127.0.0.1:{port}:{port}'],'extra_hosts':['host.docker.internal:host-gateway'],'volumes':[f'{name}-data:/app/data']}
    local['volumes'][f'{name}-data']={}

aws_apps={'services':{},'volumes':{}}
for name,port in services:
    env={'JAVA_TOOL_OPTIONS':'-Xms128m -Xmx384m -XX:+ExitOnOutOfMemoryError'}
    if name in ('catalog','orders','audit','report'):
        env.update({'DB_USER':'P360_'+name.upper(),'DB_PASSWORD':'${'+name.upper()+'_DB_PASSWORD:?set schema password}'})
    aws_apps['services'][name]={'image':'${IMAGE_REPOSITORY:?set repository}/'+name+':${IMAGE_TAG:-1.0.0}','restart':'unless-stopped','env_file':['common.env'],'environment':env,'mem_limit':'768m','volumes':[name+'-data:/app/data'],'logging':{'driver':'json-file','options':{'max-size':'10m','max-file':'3'}}}
    aws_apps['volumes'][name+'-data']={}
aws_apps['services']['bff']['ports']=['8080:8080']
aws_apps['services']['mailpit']={'image':'axllent/mailpit:v1.24','restart':'unless-stopped','ports':['127.0.0.1:8025:8025'],'mem_limit':'128m'}
# Front React compilado y servido por nginx; el ALB le envía todo lo que no es /api.
aws_apps['services']['web']={'image':'${IMAGE_REPOSITORY:?set repository}/web:${IMAGE_TAG:-1.0.0}','restart':'unless-stopped','ports':['8081:8081'],'mem_limit':'64m','logging':{'driver':'json-file','options':{'max-size':'10m','max-file':'3'}}}
write('infra/apps/compose.yml',aws_apps)

local['services']['mailpit']={'image':'axllent/mailpit:v1.24','ports':['127.0.0.1:8025:8025']}
import copy
for name,service in mq['services'].items():
    local['services'][name]=copy.deepcopy(service)
    local['services'][name]['volumes']=[v.replace('./rabbitmq.conf','../mq/rabbitmq.conf') for v in service['volumes']]
local['services'].update(copy.deepcopy(kafka['services']))
local['volumes'].update(mq['volumes']);local['volumes'].update(kafka['volumes'])
for name,_ in services:
    env=local['services'][name]['environment'];env['RABBIT_ADDRESSES']=','.join(f'rabbit{i}:5672' for i in RABBIT_NODES);env['RABBIT_QUORUM_SIZE']=str(len(RABBIT_NODES));env['APP_RABBIT_QUORUM_SIZE']=str(len(RABBIT_NODES));env['RABBIT_MANAGEMENT_URL']='http://rabbit1:15672';env['KAFKA_BOOTSTRAP_SERVERS']=bootstrap
    local['services'][name]['depends_on']={**{f'rabbit{i}':{'condition':'service_healthy'} for i in RABBIT_NODES},'init-topics':{'condition':'service_completed_successfully'}}
local['services']['bff']['ports']=['127.0.0.1:${BFF_HOST_PORT:-8080}:8080']
# Oracle local (mismo motor que RDS): un esquema por servicio con datos, creado por infra/db/local-init.
local['services']['oracle']={'image':'gvenzl/oracle-free:23-slim-faststart','restart':'unless-stopped','environment':{'ORACLE_PASSWORD':'${ORACLE_PASSWORD:?set oracle admin password}','APP_SCHEMA_PASSWORD':'${DB_SCHEMA_PASSWORD:?set schema password}'},'ports':['127.0.0.1:${ORACLE_HOST_PORT:-1522}:1521'],'volumes':['oracle-data:/opt/oracle/oradata','../db/local-init:/container-entrypoint-initdb.d:ro'],'healthcheck':{'test':['CMD','healthcheck.sh'],'interval':'10s','timeout':'5s','retries':60,'start_period':'30s'}}
local['volumes']['oracle-data']={}
for name in ('catalog','orders','audit','report'):
    env=local['services'][name]['environment']
    env.update({'SPRING_PROFILES_ACTIVE':'aws','DB_URL':'jdbc:oracle:thin:@//oracle:1521/FREEPDB1','DB_USER':'P360_'+name.upper(),'DB_PASSWORD':'${DB_SCHEMA_PASSWORD:?set schema password}'})
    local['services'][name]['depends_on']['oracle']={'condition':'service_healthy'}
write('infra/local/compose.yml',local)

# Existing VPC/subnets are supplied by the operator. No AWS operation is performed.
ref=lambda x:{'Ref':x}
att=lambda r,a:{'Fn::GetAtt':[r,a]}
sub=lambda s:{'Fn::Sub':s}
t={'AWSTemplateFormatVersion':'2010-09-09','Description':'Pedidos360: three EC2 (apps, RabbitMQ, Kafka), RDS Oracle, private ALB and JWT HTTP API. Creates billable resources.','Parameters':{'VpcId':{'Type':'AWS::EC2::VPC::Id'},'PrivateSubnets':{'Type':'List<AWS::EC2::Subnet::Id>','Description':'At least two private subnets in different AZs, with outbound access via NAT or endpoints'},'AmiId':{'Type':'AWS::SSM::Parameter::Value<AWS::EC2::Image::Id>','Default':'/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64'},'AppInstanceType':{'Type':'String','Default':'t3.large'},'MqInstanceType':{'Type':'String','Default':'t3.small'},'KafkaInstanceType':{'Type':'String','Default':'t3.medium'},'DbInstanceClass':{'Type':'String','Default':'db.t3.medium'},'EntraIssuer':{'Type':'String','AllowedPattern':'https://.+'},'EntraAudience':{'Type':'String','Description':'Exact aud claim of the API access token'},'FrontendOrigin':{'Type':'String','Default':'http://localhost:5173'}},'Resources':{},'Outputs':{}}
r=t['Resources']
for name in ('AppSG','BrokerSG','DatabaseSG','AlbSG','LinkSG'):
    r[name]={'Type':'AWS::EC2::SecurityGroup','Properties':{'GroupDescription':'Pedidos360 '+name,'VpcId':ref('VpcId')}}
for name,target,source,port,end in [('AlbToBff','AppSG','AlbSG',8080,8080),('AlbToWeb','AppSG','AlbSG',8081,8081),('LinkToAlb','AlbSG','LinkSG',80,80),('OracleFromApps','DatabaseSG','AppSG',1521,1521),('AmqpFromApps','BrokerSG','AppSG',5672,5672+len(RABBIT_NODES)-1),('RabbitManagementFromApps','BrokerSG','AppSG',15672,15672),('KafkaFromApps','BrokerSG','AppSG',9092,9094)]:
    r[name]={'Type':'AWS::EC2::SecurityGroupIngress','Properties':{'GroupId':ref(target),'SourceSecurityGroupId':ref(source),'IpProtocol':'tcp','FromPort':port,'ToPort':end}}
r['Ec2Role']={'Type':'AWS::IAM::Role','Properties':{'AssumeRolePolicyDocument':{'Version':'2012-10-17','Statement':[{'Effect':'Allow','Principal':{'Service':'ec2.amazonaws.com'},'Action':'sts:AssumeRole'}]},'ManagedPolicyArns':[sub('arn:${AWS::Partition}:iam::aws:policy/AmazonSSMManagedInstanceCore'),sub('arn:${AWS::Partition}:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly')]}}
r['Ec2Profile']={'Type':'AWS::IAM::InstanceProfile','Properties':{'Roles':[ref('Ec2Role')]}}
userdata='''#!/bin/bash
set -eu
dnf install -y docker
systemctl enable --now docker
mkdir -p /usr/local/lib/docker/cli-plugins /opt/pedidos360
curl -fsSL https://github.com/docker/compose/releases/download/v2.39.4/docker-compose-linux-x86_64 -o /usr/local/lib/docker/cli-plugins/docker-compose
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
'''
for name in ('apps','mq','kafka'):
    logical='Ec2'+''.join(p.title() for p in name.split('-'))
    r[logical]={'Type':'AWS::EC2::Instance','Properties':{'ImageId':ref('AmiId'),'InstanceType':ref({'apps':'AppInstanceType','mq':'MqInstanceType','kafka':'KafkaInstanceType'}[name]),'SubnetId':{'Fn::Select':[0,ref('PrivateSubnets')]},'SecurityGroupIds':[ref('BrokerSG' if name in ('mq','kafka') else 'AppSG')],'IamInstanceProfile':ref('Ec2Profile'),'MetadataOptions':{'HttpTokens':'required'},'BlockDeviceMappings':[{'DeviceName':'/dev/xvda','Ebs':{'VolumeSize':40,'VolumeType':'gp3','Encrypted':True}}],'UserData':{'Fn::Base64':userdata},'Tags':[{'Key':'Name','Value':'pedidos360-'+name}]}}
    t['Outputs'][logical+'PrivateIp']={'Value':att(logical,'PrivateIp')}
r['DbSubnetGroup']={'Type':'AWS::RDS::DBSubnetGroup','Properties':{'DBSubnetGroupDescription':'Pedidos360 private Oracle subnets','SubnetIds':ref('PrivateSubnets')}}
r['Oracle']={'Type':'AWS::RDS::DBInstance','DeletionPolicy':'Snapshot','UpdateReplacePolicy':'Snapshot','Properties':{'Engine':'oracle-se2','LicenseModel':'license-included','DBInstanceClass':ref('DbInstanceClass'),'AllocatedStorage':'20','MaxAllocatedStorage':100,'StorageType':'gp3','StorageEncrypted':True,'DBName':'P360','MasterUsername':'p360master','ManageMasterUserPassword':True,'DBSubnetGroupName':ref('DbSubnetGroup'),'VPCSecurityGroups':[ref('DatabaseSG')],'PubliclyAccessible':False,'BackupRetentionPeriod':7,'DeletionProtection':True,'CopyTagsToSnapshot':True}}
r['Alb']={'Type':'AWS::ElasticLoadBalancingV2::LoadBalancer','Properties':{'Scheme':'internal','Type':'application','Subnets':ref('PrivateSubnets'),'SecurityGroups':[ref('AlbSG')]}}
r['TargetGroup']={'Type':'AWS::ElasticLoadBalancingV2::TargetGroup','Properties':{'VpcId':ref('VpcId'),'Port':8080,'Protocol':'HTTP','TargetType':'instance','HealthCheckPath':'/actuator/health','Targets':[{'Id':ref('Ec2Apps'),'Port':8080}]}}
r['WebTargetGroup']={'Type':'AWS::ElasticLoadBalancingV2::TargetGroup','Properties':{'VpcId':ref('VpcId'),'Port':8081,'Protocol':'HTTP','TargetType':'instance','HealthCheckPath':'/','Targets':[{'Id':ref('Ec2Apps'),'Port':8081}]}}
# El ALB envía /api al BFF y todo lo demás al front (nginx).
r['Listener']={'Type':'AWS::ElasticLoadBalancingV2::Listener','Properties':{'LoadBalancerArn':ref('Alb'),'Port':80,'Protocol':'HTTP','DefaultActions':[{'Type':'forward','TargetGroupArn':ref('WebTargetGroup')}]}}
r['ApiListenerRule']={'Type':'AWS::ElasticLoadBalancingV2::ListenerRule','Properties':{'ListenerArn':ref('Listener'),'Priority':10,'Conditions':[{'Field':'path-pattern','PathPatternConfig':{'Values':['/api','/api/*']}}],'Actions':[{'Type':'forward','TargetGroupArn':ref('TargetGroup')}]}}
r['HttpApi']={'Type':'AWS::ApiGatewayV2::Api','Properties':{'Name':'pedidos360','ProtocolType':'HTTP','CorsConfiguration':{'AllowOrigins':[ref('FrontendOrigin')],'AllowHeaders':['Authorization','Content-Type','X-Correlation-Id'],'AllowMethods':['GET','POST','PUT','DELETE','OPTIONS']}}}
r['JwtAuthorizer']={'Type':'AWS::ApiGatewayV2::Authorizer','Properties':{'ApiId':ref('HttpApi'),'Name':'entra-jwt','AuthorizerType':'JWT','IdentitySource':['$request.header.Authorization'],'JwtConfiguration':{'Issuer':ref('EntraIssuer'),'Audience':[ref('EntraAudience')]}}}
r['VpcLink']={'Type':'AWS::ApiGatewayV2::VpcLink','Properties':{'Name':'pedidos360','SubnetIds':ref('PrivateSubnets'),'SecurityGroupIds':[ref('LinkSG')]}}
r['Integration']={'Type':'AWS::ApiGatewayV2::Integration','Properties':{'ApiId':ref('HttpApi'),'IntegrationType':'HTTP_PROXY','IntegrationMethod':'ANY','IntegrationUri':ref('Listener'),'ConnectionType':'VPC_LINK','ConnectionId':ref('VpcLink'),'PayloadFormatVersion':'1.0','RequestParameters':{'overwrite:path':'$request.path'}}}
for logical,path in [('Root','/api'),('Api','/api/{proxy+}')]:
    for method in ('GET','POST','PUT','DELETE'):
        route_name = 'Route' + logical + method.title()
        r[route_name]={'Type':'AWS::ApiGatewayV2::Route','Properties':{'ApiId':ref('HttpApi'),'RouteKey':method+' '+path,'AuthorizationType':'JWT','AuthorizationScopes':['access_as_user'],'AuthorizerId':ref('JwtAuthorizer'),'Target':sub('integrations/${Integration}')}}
# Archivos estáticos del front: públicos (la página de login debe cargar sin token). /api/* sigue con JWT.
for logical,path in [('WebRoot','/'),('WebProxy','/{proxy+}')]:
    r['Route'+logical]={'Type':'AWS::ApiGatewayV2::Route','Properties':{'ApiId':ref('HttpApi'),'RouteKey':'GET '+path,'AuthorizationType':'NONE','Target':sub('integrations/${Integration}')}}
r['Stage']={'Type':'AWS::ApiGatewayV2::Stage','Properties':{'ApiId':ref('HttpApi'),'StageName':'$default','AutoDeploy':True,'DefaultRouteSettings':{'ThrottlingBurstLimit':100,'ThrottlingRateLimit':50}}}
t['Outputs']['ApiUrl']={'Value':att('HttpApi','ApiEndpoint')}
t['Outputs']['WebUrl']={'Value':{'Fn::Join':['',[att('HttpApi','ApiEndpoint'),'/']]},'Description':'Front React publicado; registrar <WebUrl>redirect.html como redirect URI SPA en Entra'}
t['Outputs']['OracleEndpoint']={'Value':att('Oracle','Endpoint.Address')}
t['Outputs']['MasterSecretArn']={'Value':att('Oracle','MasterUserSecret.SecretArn')}
write('infra/aws/cloudformation.json',t)
