import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("rust")
}

val tauriProperties = Properties().apply {
    val propFile = file("tauri.properties")
    if (propFile.exists()) {
        propFile.inputStream().use { load(it) }
    }
}

// Release signing. Neither the keystore nor a path to it lives in the repo,
// which is public (AGPL). Gradle reads a key.properties whose location is in
// the environment variable LU_ANDROID_KEY_PROPERTIES, and nothing else: a
// key.properties lying next to this project is NOT picked up by itself, so no
// build signs with a real key by accident. Without the variable the release
// is built unsigned and the build does not stop.
//   Throwaway key: scripts/mobile/release/make-wegwerf-keystore.sh
//   Expected keys: storeFile, keyAlias, storePassword, keyPassword
// Guard: src/lib/__tests__/mobile-ios-fallen.test.ts
val keystoreProperties = Properties().apply {
    val path = System.getenv("LU_ANDROID_KEY_PROPERTIES")
    if (!path.isNullOrBlank() && file(path).isFile) {
        file(path).inputStream().use { load(it) }
    }
}
val hasReleaseKeystore = keystoreProperties.getProperty("storeFile")?.let { file(it).isFile } == true

android {
    compileSdk = 36
    namespace = "com.purpledoubled.locallyuncensored"
    defaultConfig {
        manifestPlaceholders["usesCleartextTraffic"] = "false"
        applicationId = "com.purpledoubled.locallyuncensored"
        // Trecompi Studio: targetSdk 28 é o último em que o Android deixa um
        // app sem root executar binários do próprio filesDir (o Debian do
        // PRoot). A partir do 29 o SELinux nega execve() ali.
        minSdk = 26
        targetSdk = 28
        ndk {
            abiFilters += listOf("arm64-v8a")
        }
        versionCode = tauriProperties.getProperty("tauri.android.versionCode", "1").toInt()
        versionName = tauriProperties.getProperty("tauri.android.versionName", "1.0")
    }
    signingConfigs {
        // Só V2/V3: a assinatura V1 (JAR) lê e assina cada entrada do APK, o
        // que com gigabytes de rootfs deixa a instalação e o build lentos.
        getByName("debug") {
            enableV1Signing = false
            enableV2Signing = true
            enableV3Signing = true
        }
        if (hasReleaseKeystore) {
            create("release") {
                keyAlias = keystoreProperties.getProperty("keyAlias")
                keyPassword = keystoreProperties.getProperty("keyPassword")
                storeFile = file(keystoreProperties.getProperty("storeFile"))
                storePassword = keystoreProperties.getProperty("storePassword")
                enableV1Signing = false
                enableV2Signing = true
                enableV3Signing = true
            }
        }
    }
    // Os blocos do rootfs ficam sem compressão no APK: o RootfsService lê
    // com openFd/streaming, e recomprimir zstd só gastaria tempo de build.
    // Todos os sufixos .00 a .99: um bloco .10 comprimido derruba o openFd.
    androidResources {
        noCompress += listOf("zst", "so") + (0..99).map { "%02d".format(it) }
    }
    // targetSdk 28 (ver defaultConfig) é proposital e o APK é instalado fora
    // da Play Store. Sem isto o lintVitalRelease aborta todo build de release
    // com ExpiredTargetSdkVersion, que é só uma regra de publicação da Play.
    lint {
        disable += "ExpiredTargetSdkVersion"
    }
    // Bibliotecas extraídas para nativeLibraryDir na instalação: é de lá que
    // libproot.so, libproot-loader.so e libpbdump.so são executados.
    packaging {
        jniLibs {
            useLegacyPackaging = true
        }
    }
    buildTypes {
        getByName("debug") {
            manifestPlaceholders["usesCleartextTraffic"] = "true"
            isDebuggable = true
            isJniDebuggable = true
            isMinifyEnabled = false
            packaging {                jniLibs.keepDebugSymbols.add("*/arm64-v8a/*.so")
                jniLibs.keepDebugSymbols.add("*/armeabi-v7a/*.so")
                jniLibs.keepDebugSymbols.add("*/x86/*.so")
                jniLibs.keepDebugSymbols.add("*/x86_64/*.so")
            }
        }
        getByName("release") {
            isMinifyEnabled = true
            if (hasReleaseKeystore) {
                signingConfig = signingConfigs.getByName("release")
            }
            proguardFiles(
                *fileTree(".") { include("**/*.pro") }
                    .plus(getDefaultProguardFile("proguard-android-optimize.txt"))
                    .toList().toTypedArray()
            )
        }
    }
    kotlinOptions {
        jvmTarget = "1.8"
    }
    buildFeatures {
        buildConfig = true
    }
}

rust {
    rootDirRel = "../../../"
}

dependencies {
    implementation("androidx.webkit:webkit:1.14.0")
    implementation("androidx.appcompat:appcompat:1.7.1")
    implementation("androidx.activity:activity-ktx:1.10.1")
    implementation("com.google.android.material:material:1.12.0")
    // Trecompi Studio: zstd + tar em streaming no RootfsService.
    implementation("com.github.luben:zstd-jni:1.5.7-4@aar")
    implementation("org.apache.commons:commons-compress:1.27.1")
    testImplementation("junit:junit:4.13.2")
    // org.json do android.jar é só stub nos testes da JVM (RootfsImport.parseManifest, RootfsDownload).
    testImplementation("org.json:json:20250517")
    androidTestImplementation("androidx.test.ext:junit:1.1.4")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.5.0")
}

apply(from = "tauri.build.gradle.kts")