import { chown, chmod } from "node:fs/promises";
import { connect, createServer, type Server, type Socket } from "node:net";
import { join } from "node:path";

export const gatewayPort = 17001;
export const callbackPort = 17002;
export const egressPort = 17003;

export interface SandboxEndpoint {
  readonly host: string;
  readonly port: number;
}

export type SandboxUnixBinder = (socketPath: string, uid: number) => Promise<() => Promise<void>>;

export interface SandboxEndpoints {
  readonly gateway?: SandboxEndpoint;
  readonly callback?: SandboxEndpoint;
  readonly egress?: SandboxUnixBinder;
}

export interface SandboxRelayTarget {
  readonly name: "gateway" | "callback" | "egress";
  readonly port: number;
}

export async function openSandboxRelays(
  directory: string,
  uid: number,
  endpoints: SandboxEndpoints,
): Promise<{ relays: SandboxRelayTarget[]; close: () => Promise<void> }> {
  const servers: Server[] = [];
  const customClosers: Array<() => Promise<void>> = [];
  const connections = new Set<Socket>();
  const relays: SandboxRelayTarget[] = [];

  const close = async () => {
    for (const socket of connections) socket.destroy();
    await Promise.allSettled([
      ...servers.map(
        (server) =>
          new Promise<void>((resolve, reject) => {
            server.close((error) => (error ? reject(error) : resolve()));
          }),
      ),
      ...customClosers.map((fn) => fn()),
    ]);
  };

  try {
    const tcpRelays: Array<readonly ["gateway" | "callback", number, SandboxEndpoint | undefined]> = [
      ["gateway", gatewayPort, endpoints.gateway],
      ["callback", callbackPort, endpoints.callback],
    ];
    for (const [name, port, destination] of tcpRelays) {
      if (!destination) continue;
      const filename = join(directory, name + ".sock");
      const server = createServer({ allowHalfOpen: true }, (incoming) => {
        const outgoing = connect({ ...destination, allowHalfOpen: true });
        const forward = (source: Socket, target: Socket) => {
          connections.add(source);
          source.on("error", (error) => target.destroy(error));
          source.once("close", () => {
            connections.delete(source);
            target.destroy();
          });
          source.pipe(target);
        };
        forward(incoming, outgoing);
        forward(outgoing, incoming);
      });
      await new Promise<void>((resolve, reject) => {
        server.once("error", reject);
        server.listen(filename, () => {
          server.off("error", reject);
          resolve();
        });
      });
      servers.push(server);
      await chown(filename, uid, uid);
      await chmod(filename, 0o600);
      relays.push({ name, port });
    }
    if (endpoints.egress) {
      const filename = join(directory, "egress.sock");
      const closeEgress = await endpoints.egress(filename, uid);
      customClosers.push(closeEgress);
      relays.push({ name: "egress", port: egressPort });
    }
    return { relays, close };
  } catch (error) {
    await close();
    throw error;
  }
}
