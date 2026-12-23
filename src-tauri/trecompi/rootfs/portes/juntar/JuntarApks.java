import com.reandroid.apk.APKLogger;
import com.reandroid.apk.ApkBundle;
import com.reandroid.apk.ApkModule;
import com.reandroid.arsc.chunk.xml.AndroidManifestBlock;
import com.reandroid.arsc.chunk.xml.ResXmlAttribute;
import com.reandroid.arsc.chunk.xml.ResXmlElement;
import java.io.File;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/**
 * Junta os APKs de um aplicativo dividido (os de dentro de um XAPK, APKS ou
 * APKM) num APK só, com a ARSCLib. Sai sem assinatura: quem chama assina.
 */
public final class JuntarApks {
    private static final int NAME = 0x01010003;
    // isSplitRequired, requiredSplitTypes, splitTypes
    private static final int[] DE_DIVIDIDO = {0x01010591, 0x0101064e, 0x0101064f};
    private static final int EXTRACT_NATIVE_LIBS = 0x010104ea;
    private static final Set<String> SOBRAS = Set.of(
        "com.android.vending.splits.required", "com.android.vending.splits", "com.android.vending.derived.apk.id",
        "com.android.stamp.source", "com.android.stamp.type");

    private static final class Avisos implements APKLogger {
        @Override public void logMessage(String m) { }
        @Override public void logVerbose(String m) { }
        @Override public void logError(String m, Throwable t) {
            System.err.println("aviso: " + m + (t == null ? "" : " (" + t + ")"));
        }
    }

    /** O base é o APK que não é divisão; a ARSCLib só o acha se ele tiver ícone. */
    private static final class Pacote extends ApkBundle {
        @Override public ApkModule getBaseModule() {
            for (ApkModule m : getApkModuleList()) {
                if (m.getSplit() == null) {
                    return m;
                }
            }
            return null;
        }
    }

    private static boolean sobra(ResXmlElement e) {
        ResXmlAttribute nome = e.searchAttributeByResourceId(NAME);
        return "meta-data".equals(e.getName()) && nome != null && SOBRAS.contains(nome.getValueAsString());
    }

    /**
     * O bundletool escreve o mesmo pedaço uma vez por versão do Android
     * (base-master.apk, base-master_2.apk): fica o primeiro de cada um.
     */
    private static void escolher(ApkBundle pacote) {
        Set<String> vistos = new HashSet<>();
        List<ApkModule> todos = new ArrayList<>(pacote.getApkModuleList());
        todos.sort(Comparator.comparing(ApkModule::getModuleName));
        for (ApkModule m : todos) {
            if (!vistos.add(String.valueOf(m.getSplit()))) {
                pacote.removeApkModule(m.getModuleName());
            }
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 2) {
            System.err.println("uso: juntar-apks PASTA SAIDA.apk   (PASTA com o APK base e os divididos)");
            System.exit(2);
        }
        File saida = new File(args[1]).getAbsoluteFile();
        try (Pacote pacote = new Pacote()) {
            pacote.setAPKLogger(new Avisos());
            pacote.loadApkDirectory(new File(args[0]));
            escolher(pacote);
            if (pacote.getBaseModule() == null) {
                System.err.println("juntar-apks: não achei o APK base em " + args[0]);
                System.exit(1);
            }
            int quantos = pacote.countModules();
            ApkModule junto = pacote.mergeModules();
            AndroidManifestBlock manifesto = junto.getAndroidManifest();
            ResXmlElement app = manifesto.getApplicationElement();
            for (ResXmlElement e : new ResXmlElement[] {manifesto.getManifestElement(), app}) {
                for (int id : DE_DIVIDIDO) {
                    e.removeAttributesWithId(id);
                }
            }
            // Sem isto o Android tira as bibliotecas do APK ao instalar, estejam
            // elas comprimidas ou não.
            app.removeAttributesWithId(EXTRACT_NATIVE_LIBS);
            app.removeElementsIf(JuntarApks::sobra);
            manifesto.refreshFull();
            File parcial = new File(saida.getPath() + ".parcial");
            junto.writeApk(parcial);
            junto.close();
            Files.move(parcial.toPath(), saida.toPath(), StandardCopyOption.REPLACE_EXISTING);
            System.out.println(quantos + " APKs em " + saida.getName() + " (" + (saida.length() >> 10) + " KB, sem assinatura)");
        }
    }
}
