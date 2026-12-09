set -e
rm -rf /src/classes /tmp/gen; mkdir -p /src/classes /tmp/gen
javac -cp "/runtime-libs/*" -d /tmp/gen /src/FusionGenerate.java
java -cp "/tmp/gen:/runtime-libs/*" FusionGenerate /src/classes
javac -d /src/classes /src/FusionTables.java
cd /src/classes && jar --create --file /src/fusion-extension.jar .
jar tf /src/fusion-extension.jar | grep -E 'Fusion(Ping|Tables)'