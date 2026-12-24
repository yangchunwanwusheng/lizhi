# 换源：BASE_REGISTRY换基础镜像的来源，NPM_REGISTRY换npm包的来源，说明见docs/deployment.md
ARG BASE_REGISTRY=docker.io/library
FROM scratch AS voice-archive

FROM ${BASE_REGISTRY}/python:3.12-alpine AS voice-model
WORKDIR /voice
COPY scripts/prepare_voice.py scripts/prepare_voice.py
COPY scripts/prepare_observations.py scripts/prepare_observations.py
ARG WITH_LOCAL_VOICE=1
ARG WITH_LOCAL_OBSERVATIONS=1
# 两份都是可选的本机模型，来自境外站点。10秒连不上，或者3分钟下不完，就跳过。用到它们的地方会说明没装，其余功能照常
RUN --mount=from=voice-archive,target=/archive \
    mkdir -p public/observations && if [ "$WITH_LOCAL_OBSERVATIONS" = "1" ]; then \
      if [ -f /archive/face_landmarker.task ] && [ -f /archive/pose_landmarker_lite.task ]; then python scripts/prepare_observations.py --source /archive; \
      else python -c "import socket; socket.create_connection(('storage.googleapis.com', 443), 10)" && timeout 180 python scripts/prepare_observations.py || { rm -rf public/observations/*; echo "已跳过：镜头观察用的模型没有下载到"; }; fi; fi
RUN --mount=from=voice-archive,target=/archive \
    mkdir -p public/voice && if [ "$WITH_LOCAL_VOICE" = "1" ]; then \
      if [ -f /archive/vosk-model-small-cn-0.22.zip ]; then python scripts/prepare_voice.py --archive /archive/vosk-model-small-cn-0.22.zip; \
      else python -c "import socket; socket.create_connection(('alphacephei.com', 443), 10)" && timeout 180 python scripts/prepare_voice.py || { rm -rf public/voice/*; echo "已跳过：旧版工作区的本机听写模型没有下载到"; }; fi; fi

FROM ${BASE_REGISTRY}/node:22-alpine AS builder
ARG NPM_REGISTRY=https://registry.npmjs.org
# 下载中途被掐断时多试几次，默认只试两次
ENV npm_config_fetch_retries=6 npm_config_fetch_retry_maxtimeout=120000
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund --registry="$NPM_REGISTRY"
COPY . .
COPY --from=voice-model /voice/public/voice/ ./public/voice/
COPY --from=voice-model /voice/public/observations/ ./public/observations/
RUN npm run build

FROM ${BASE_REGISTRY}/nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html
EXPOSE 80
