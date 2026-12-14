# Multi-stage build для минимального размера образа

# Этап сборки
FROM golang:1.21-alpine AS builder

WORKDIR /build

COPY go.mod ./
COPY go.sum* ./
RUN go mod download

COPY . .

RUN CGO_ENABLED=0 GOOS=linux go build -a -installsuffix cgo -o server ./cmd/server

# Финальный образ
FROM alpine:3.20

RUN apk --no-cache add ca-certificates && \
    addgroup -g 10001 mcp && \
    adduser -D -u 10001 -G mcp mcp

WORKDIR /app

COPY --from=builder --chown=10001:10001 /build/server /app/server

USER 10001

ENV HOME=/tmp \
    PORT=8000

EXPOSE 8000

CMD ["/app/server"]
