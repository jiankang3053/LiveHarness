package io.liveharness.gateway;

import java.util.concurrent.CountDownLatch;

/**
 * CLI entrypoint for the LiveHarness JDK 17 Non-Blocking NIO Gateway Sidecar.
 */
public final class Main {

    public static void main(String[] args) throws Exception {
        String host = "127.0.0.1";
        int port = 8088;
        String upstream = "http://127.0.0.1:8000";
        double rate = 200.0;
        double burst = 400.0;
        int cbFailures = 5;
        long cbWindowMs = 10_000L;
        long cbOpenMs = 5_000L;

        for (int i = 0; i < args.length - 1; i++) {
            switch (args[i]) {
                case "--host" -> host = args[++i];
                case "--port" -> port = Integer.parseInt(args[++i]);
                case "--upstream" -> upstream = args[++i];
                case "--rate-limit" -> rate = Double.parseDouble(args[++i]);
                case "--burst" -> burst = Double.parseDouble(args[++i]);
                case "--cb-failures" -> cbFailures = Integer.parseInt(args[++i]);
                case "--cb-window-ms" -> cbWindowMs = Long.parseLong(args[++i]);
                case "--cb-open-ms" -> cbOpenMs = Long.parseLong(args[++i]);
                default -> {}
            }
        }

        NioGatewayServer server = new NioGatewayServer(
                host, port, upstream, rate, burst, cbFailures, cbWindowMs, cbOpenMs);
        server.start();
        System.out.printf(
                "LiveHarness JDK 17 NIO Gateway listening on http://%s:%d -> upstream %s (rate=%.1f/s burst=%.1f)%n",
                host, server.getPort(), upstream, rate, burst);

        CountDownLatch latch = new CountDownLatch(1);
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            server.stop();
            latch.countDown();
        }));
        latch.await();
    }
}
