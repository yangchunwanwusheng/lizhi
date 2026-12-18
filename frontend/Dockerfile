FROM scratch AS voice-archive

FROM python:3.12-alpine AS voice-model
WORKDIR /voice
COPY scripts/prepare_voice.py scripts/prepare_voice.py
COPY scripts/prepare_observations.py scripts/prepare_observations.py
ARG WITH_LOCAL_VOICE=1
ARG WITH_LOCAL_OBSERVATIONS=1
RUN --mount=from=voice-archive,target=/archive \
    mkdir -p public/observations && if [ "$WITH_LOCAL_OBSERVATIONS" = "1" ]; then \
      if [ -f /archive/face_landmarker.task ] && [ -f /archive/pose_landmarker_lite.task ]; then python scripts/prepare_observations.py --source /archive; \
      else python scripts/prepare_observations.py; fi; fi
RUN --mount=from=voice-archive,target=/archive \
    mkdir -p public/voice && if [ "$WITH_LOCAL_VOICE" = "1" ]; then \
      if [ -f /archive/vosk-model-small-cn-0.22.zip ]; then python scripts/prepare_voice.py --archive /archive/vosk-model-small-cn-0.22.zip; \
      else python scripts/prepare_voice.py; fi; fi

FROM node:22-alpine AS builder
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY . .
COPY --from=voice-model /voice/public/voice/ ./public/voice/
COPY --from=voice-model /voice/public/observations/ ./public/observations/
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html
EXPOSE 80
