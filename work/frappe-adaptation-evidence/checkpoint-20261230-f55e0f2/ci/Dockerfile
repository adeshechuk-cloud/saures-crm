# Build with an empty context on the isolated Linux CI host only.
ARG RUNNER_DIGEST
FROM ghcr.io/actions/actions-runner:2.339.1@${RUNNER_DIGEST}
USER root
RUN test "$(dpkg --print-architecture)" = amd64 \
    && apt-get update \
    && apt-get install -y --no-install-recommends python3.12-venv diffutils \
    && python3.12 -m venv /opt/ci \
    && printf '%s\n' \
        'openpyxl==3.1.5 --hash=sha256:5282c12b107bffeef825f4617dc029afaf41d0ea60823bbb665ef3079dc79de2' \
        'et-xmlfile==2.0.0 --hash=sha256:7a91720bc756843502c3b7504c77b8fe44217c85c537d85037f0f536151b2caa' \
        > /opt/ci/requirements.txt \
    && /opt/ci/bin/python -I -m pip --isolated install --disable-pip-version-check --no-cache-dir \
       --only-binary=:all: --require-hashes --no-deps -r /opt/ci/requirements.txt \
    && /opt/ci/bin/python -I -m pip check
RUN install -d /usr/local/lib/docker/cli-plugins \
    && curl --fail --location --proto '=https' --proto-redir '=https' --max-time 120 \
       https://github.com/docker/compose/releases/download/v5.8.1/docker-compose-linux-x86_64 \
       --output /usr/local/lib/docker/cli-plugins/docker-compose \
    && echo 'cf2713394ca63900da5d00e0be12045634cea93a504e1ab2f2ae24eed7f2d359  /usr/local/lib/docker/cli-plugins/docker-compose' | sha256sum --check - \
    && chmod 0755 /usr/local/lib/docker/cli-plugins/docker-compose
ENV PATH="/opt/ci/bin:${PATH}"
WORKDIR /home/runner
USER runner
RUN test "$(id -u)" != 0 && test -w . && test -x ./run.sh \
    && git --version && command -v cmp && command -v timeout \
    && python -I -c "import sys,openpyxl,et_xmlfile; assert sys.version_info[:2]==(3,12) and openpyxl.__version__=='3.1.5' and et_xmlfile.__version__=='2.0.0'" \
    && docker compose version \
    && echo 'services: {probe: {image: unused}}' | docker compose --env-file /dev/null -p test -f - config --format json >/dev/null
