<p align="center"><img src="https://raw.githubusercontent.com/SoftOboros/scjson/main/scjson.png" alt="scjson logo" width="200"/></p>

# scjson Java Package

This directory contains the Java implementation of **scjson** using Maven. It provides a command line interface to convert between `.scxml` and `.scjson` documents and validate them against the shared schema.

## Build

```bash
cd java && mvn package -DskipTests
```

## Command Line Usage

```bash
java -jar target/scjson.jar json path/to/machine.scxml
java -jar target/scjson.jar xml path/to/machine.scjson
java -jar target/scjson.jar validate path/to/dir -r
java -jar target/scjson.jar run path/to/machine.scxml -e events.json -o trace.json
```

### Java Proxy Setup

The Java implementation uses Maven. If your environment requires an HTTP/HTTPS
proxy, create `~/.m2/settings.xml` with proxy settings before building:

```xml
<settings>
  <proxies>
    <proxy>
      <id>internal-proxy</id>
      <active>true</active>
      <protocol>http</protocol>
      <host>proxy</host>
      <port>8080</port>
      <nonProxyHosts>localhost|127.0.0.1</nonProxyHosts>s
    </proxy>
    <proxy>
      <id>internal-proxy-https</id>
      <active>true</active>
      <protocol>https</protocol>
      <host>proxy</host>
      <port>8080</port>
      <nonProxyHosts>localhost|127.0.0.1</nonProxyHosts>
    </proxy>
  </proxies>
</settings>
```

Build the module with:

```bash
cd java && mvn clean install -DskipTests -B && cd ..
```

#### Running SCXML documents
You can execute a state machine using the CLI:
```bash
java -jar target/scjson.jar run examples/example.scxml -e examples/events.json -o trace.json
```
This uses `ScxmlRunner` under the hood and requires the Apache Commons SCXML library. Ensure Maven can download dependencies or has them cached locally.

## Documentation and XInclude

The converter imports authoring comments as ordered `help_text` arrays and emits
one leading comment per entry. It follows the current Python reference for
embedded charts inside `content`, where comment promotion stops. Keep the
original XML if you need those comments or exact lexical placement.

XInclude uses preserve mode. The converter keeps unresolved directives in
`other_element` with expanded names and does not read the referenced files.
Grouping children by kind can change where an include appears among states.
Keep the original XML for assembly that depends on that position.

All source code in this directory is released under the BSD 1-Clause license. See `LICENSE` and `LEGAL.md` for details.
