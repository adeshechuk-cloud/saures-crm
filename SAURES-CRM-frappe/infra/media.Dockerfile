FROM saures-media-tools:trixie AS ffmpeg
WORKDIR /build
COPY ffmpeg-9.1.tar.xz .
RUN echo '1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433  ffmpeg-9.1.tar.xz' | sha256sum -c - && tar -xf ffmpeg-9.1.tar.xz
WORKDIR /build/ffmpeg-9.1
RUN ./configure --prefix=/opt/saures/ffmpeg --enable-shared --disable-static --disable-gpl --disable-nonfree --disable-version3 \
    --disable-autodetect --disable-network --disable-programs --disable-doc --disable-debug --disable-x86asm --disable-everything \
    --enable-demuxer=mp3,ogg,mov,matroska --enable-parser=mpegaudio,opus,vorbis,mpeg4video,h264,hevc,vp8,vp9,av1,aac \
    --enable-decoder=mp3,mp3float,opus,vorbis,mpeg4,h264,hevc,vp8,vp9,av1,aac,alac,flac \
    --enable-protocol=file --extra-cflags=-O0 --disable-optimizations && make -j3 -s && make -s install
RUN mkdir -p /opt/saures/ffmpeg/licenses && cp COPYING.LGPLv2.1 LICENSE.md /opt/saures/ffmpeg/licenses/
FROM ffmpeg AS pyav
WORKDIR /build
COPY av-19.1.0.tar.gz cython-3.3.2-py3-none-any.whl setuptools-82.0.1-py3-none-any.whl ./
RUN echo 'ad3b5d28670c1fe1ea8d4754f723ed9a05748fc882ff1af41455c9c76e6262b8  av-19.1.0.tar.gz' | sha256sum -c - && \
    echo '93ebae3f7d1cd0ce5e49cdc8df2e83c54596fe2f1971767738efb78f43e4032b  cython-3.3.2-py3-none-any.whl' | sha256sum -c - && \
    echo 'a59e362652f08dcd477c78bb6e7bd9d80a7995bc73ce773050228a348ce2e5bb  setuptools-82.0.1-py3-none-any.whl' | sha256sum -c - && \
    python -m pip install --no-index --no-deps ./*.whl
ENV PKG_CONFIG_PATH=/opt/saures/ffmpeg/lib/pkgconfig
ENV CFLAGS="-O0 -g0"
ENV LDFLAGS="-Wl,-rpath,/opt/saures/ffmpeg/lib"
ENV SOURCE_DATE_EPOCH=1798329600
# PyAV links its Cython modules in os.walk order. Sort both levels before
# generating the extension list so the filesystem cannot change link order.
RUN mkdir -p tree && tar -xzf av-19.1.0.tar.gz -C tree --strip-components=1 \
    && sed -i '/^for dirname, dirnames, filenames in os.walk/a\    dirnames.sort()\n    filenames.sort()' tree/setup.py \
    && echo '8b6954ae4ebfda7b6b6d55aa9082c7f111d283e909f253a4396beb4a61609456  tree/setup.py' | sha256sum -c - \
    && PYTHONHASHSEED=0 python -m pip wheel --no-build-isolation --no-index --no-deps -w /build/dist ./tree
FROM scratch AS output
COPY --from=pyav /build/dist/ /
COPY --from=ffmpeg /opt/saures/ffmpeg/lib/*.so.* /lib/
COPY --from=ffmpeg /opt/saures/ffmpeg/licenses/ /licenses/
