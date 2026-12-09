FROM python:3-alpine

# iproute2: full `ip` (JSON output, rules). iputils: ping and arping. tzdata: time zones.
RUN apk add --no-cache iproute2 iputils tzdata

WORKDIR /app
COPY multiwanmon ./multiwanmon
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

EXPOSE 8926
ENTRYPOINT ["python3", "-m", "multiwanmon"]
CMD ["--port", "8926", "--data", "/data"]
