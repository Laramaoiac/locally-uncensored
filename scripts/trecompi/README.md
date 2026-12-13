# Build do Trecompi Studio no Colab

`build-apk.sh` faz o que a célula de build dos notebooks fazia, com as correções
descritas no topo do script. No Colab:

1. Rode a célula de toolchain de sempre (JDK 17, Node 20, Android SDK 34 + NDK
   26.3.11579264, Rust com `aarch64-linux-android`, `zstd`, `patchelf`,
   `qemu-user-static`) e acrescente `proot` ao `apt-get install`.
2. Em **Secrets** (ícone de chave na barra lateral), crie `TRECOMPI_STORE_PASS`
   com a senha da keystore e, se for usar repositórios privados, `GITHUB_TOKEN`.
3. Troque a célula de build por esta:

```python
import os
from google.colab import userdata
os.environ["TRECOMPI_STORE_PASS"] = userdata.get("TRECOMPI_STORE_PASS")
try:
    os.environ["GITHUB_TOKEN"] = userdata.get("GITHUB_TOKEN")
except Exception:
    pass
```

```bash
%%bash
set -euo pipefail
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export ANDROID_HOME=/opt/android-sdk
export NDK_HOME="$ANDROID_HOME/ndk/26.3.11579264"
export ANDROID_NDK_HOME="$NDK_HOME"
export GRADLE_OPTS="-Xmx4g -Dorg.gradle.daemon=false"
export PATH="$HOME/.cargo/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$PATH"
rm -rf /content/locally-uncensored
git clone --depth 1 -b trecompi-studio https://github.com/Laramaoiac/locally-uncensored.git /content/locally-uncensored
bash /content/locally-uncensored/scripts/trecompi/build-apk.sh
```

O APK vai para `MyDrive/trecompi/outputs/trecompi-studio.apk`. O script para com
`[ERRO]` se o rootfs ou o APK sair incompleto, e avisa com `[AVISO]` o que ficou
de fora (repositórios sem acesso). O `pbdump` é baixado de
`github.com/Laramaoiac/pbdump.cpp` num commit fixo (`TRECOMPI_PBDUMP_REF` troca o commit)
e compilado com o NDK; o Colab precisa de `cmake`, que já vem instalado.
