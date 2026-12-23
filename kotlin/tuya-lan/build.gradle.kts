plugins {
    id("com.android.library")
}

// Packaging only: the code lives in :tuya-lan-core, which produces the .jar a
// Java or desktop project consumes. This module exists so Android apps get an
// .aar, which is the only thing the Android Gradle plugin can consume.

android {
    namespace = "com.tuyalan.android"
    compileSdk = 36

    defaultConfig {
        minSdk = 24
        consumerProguardFiles("../tuya-lan-core/consumer-rules.pro")
    }

    buildTypes {
        release { isMinifyEnabled = false }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    // api, not implementation: every class must reach an app that depends on the AAR.
    api(project(":tuya-lan-core"))
}

// Compile the core's sources into this module as well, so the AAR is self-contained.
//
// Without this the AAR holds a manifest and nothing else - 1212 bytes - because the
// module has no sources of its own. An app depending on the Maven coordinates would
// still work, since `api` pulls the core transitively, but the AAR attached to every
// release was empty, which is what a reader downloads when they do not use Gradle.
android.sourceSets["main"].java.srcDir("../tuya-lan-core/src/main/kotlin")
