// Gateway dongle firmware: forwards frames between the Pi (USB serial) and plugs (ESP-NOW).
// It holds no keys and makes no decisions. Every command is authenticated end to end
// between the outlet service and the plug, so this device only has to move bytes.
#include <Arduino.h>
#include <WiFi.h>
#include <esp_now.h>
#include <esp_wifi.h>
#include <string.h>
#include "serial_frame.h"

static const uint8_t FW_VERSION = 1;
static const size_t  MAC_LEN = 6;
static const size_t  MAX_RADIO_FROM_RADIO = SF_MAX_PAYLOAD - MAC_LEN - 1;   // RX adds mac + rssi
static const size_t  MAX_KNOWN_PEERS = 16;                                  // ESP-NOW allows 20

// One event from the WiFi task to loop(). Callbacks only copy into the queue.
struct RadioEvent {
    uint8_t type;                      // SF_RX or SF_TX_STATUS
    uint8_t len;
    uint8_t body[SF_MAX_PAYLOAD];
};
static QueueHandle_t events;
static sf_reader reader;
static uint8_t own_mac[MAC_LEN];
static uint8_t known_peers[MAX_KNOWN_PEERS][MAC_LEN];
static size_t  peer_count = 0, peer_next = 0;

static void on_radio_rx(const esp_now_recv_info_t *info, const uint8_t *data, int len) {
    if (len <= 0 || (size_t)len > MAX_RADIO_FROM_RADIO) return;
    RadioEvent ev;
    ev.type = SF_RX;
    memcpy(ev.body, info->src_addr, MAC_LEN);
    ev.body[MAC_LEN] = (uint8_t)(int8_t)info->rx_ctrl->rssi;
    memcpy(ev.body + MAC_LEN + 1, data, (size_t)len);
    ev.len = (uint8_t)(MAC_LEN + 1 + (size_t)len);
    xQueueSend(events, &ev, 0);        // full queue: drop; the service retries
}

static void queue_tx_status(const uint8_t *mac, uint8_t delivered) {
    RadioEvent ev;
    ev.type = SF_TX_STATUS;
    memcpy(ev.body, mac, MAC_LEN);
    ev.body[MAC_LEN] = delivered;      // 1 = acked by the peer, 0 = no ack, 2 = not sent
    ev.len = MAC_LEN + 1;
    xQueueSend(events, &ev, 0);
}

static void on_radio_tx(const esp_now_send_info_t *info, esp_now_send_status_t status) {
    queue_tx_status(info->des_addr, status == ESP_NOW_SEND_SUCCESS ? 1 : 0);
}

static void write_frame(uint8_t type, const uint8_t *payload, uint8_t len) {
    uint8_t out[SF_MAX_PAYLOAD + SF_OVERHEAD];
    Serial.write(out, sf_encode(type, payload, len, out));
}

// ESP-NOW only sends to registered peers. Register on first use; when the table is
// full, forget the oldest, so the host can address any plug without a pairing step.
static bool ensure_peer(const uint8_t *mac) {
    if (esp_now_is_peer_exist(mac)) return true;
    if (peer_count == MAX_KNOWN_PEERS) {
        esp_now_del_peer(known_peers[peer_next]);
        peer_count--;
    }
    esp_now_peer_info_t peer = {};
    memcpy(peer.peer_addr, mac, MAC_LEN);
    peer.channel = OUTLET_RADIO_CHANNEL;
    peer.ifidx = WIFI_IF_STA;
    peer.encrypt = false;              // auth is the HMAC inside the frame (design §4.1)
    if (esp_now_add_peer(&peer) != ESP_OK) return false;
    memcpy(known_peers[peer_next], mac, MAC_LEN);
    peer_next = (peer_next + 1) % MAX_KNOWN_PEERS;
    peer_count++;
    return true;
}

static void handle_host_frame() {
    if (reader.type == SF_PING && reader.len == 0) {
        uint8_t pong[1 + MAC_LEN + 1];
        pong[0] = FW_VERSION;
        memcpy(pong + 1, own_mac, MAC_LEN);
        pong[1 + MAC_LEN] = OUTLET_RADIO_CHANNEL;
        write_frame(SF_PONG, pong, sizeof pong);
    } else if (reader.type == SF_TX && reader.len > MAC_LEN) {
        const uint8_t *mac = reader.payload;
        bool sent = ensure_peer(mac) &&
                    esp_now_send(mac, reader.payload + MAC_LEN, reader.len - MAC_LEN) == ESP_OK;
        if (!sent) queue_tx_status(mac, 2);
    }
    // Anything else is ignored: unknown types must not make the dongle do something.
}

void setup() {
    Serial.begin(115200);
    events = xQueueCreate(8, sizeof(RadioEvent));
    sf_reader_init(&reader);

    WiFi.mode(WIFI_STA);               // radio on for ESP-NOW; never joins a network
    WiFi.disconnect();
    esp_wifi_set_ps(WIFI_PS_NONE);     // stay awake: a sleeping radio misses frames
    esp_wifi_set_channel(OUTLET_RADIO_CHANNEL, WIFI_SECOND_CHAN_NONE);
    esp_wifi_get_mac(WIFI_IF_STA, own_mac);
    if (esp_now_init() != ESP_OK) { delay(1000); ESP.restart(); }
    esp_now_register_recv_cb(on_radio_rx);
    esp_now_register_send_cb(on_radio_tx);
}

void loop() {
    while (Serial.available()) {
        if (sf_feed(&reader, (uint8_t)Serial.read())) handle_host_frame();
    }
    RadioEvent ev;
    while (xQueueReceive(events, &ev, 0) == pdTRUE) write_frame(ev.type, ev.body, ev.len);
    delay(1);
}
