package finos.traderx.accountservice.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import finos.traderx.accountservice.client.CdmServiceClient;
import finos.traderx.accountservice.controller.AccountController;
import finos.traderx.accountservice.controller.AccountUserController;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.json.JsonCompareMode;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

/**
 * account-service against a stub cdm-service (a JDK HTTP server): the REST paths and JSON field
 * names stay as before, data comes from {@code /projections/...}, and a cdm-service that is
 * down or not ready gives 503.
 */
class AccountServiceCdmTest {

  /** A request the stub received: "METHOD path?query" and its body. */
  record Received(String request, String body) {
  }

  private HttpServer cdm;
  private final List<Received> received = new CopyOnWriteArrayList<>();
  /** Canned responses by "METHOD path?query": status and body. */
  private final Map<String, Map.Entry<Integer, String>> responses = new ConcurrentHashMap<>();
  private final PeopleValidationService people = mock(PeopleValidationService.class);

  @BeforeEach
  void startStub() throws IOException {
    cdm = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    cdm.createContext("/", this::handle);
    cdm.start();
  }

  @AfterEach
  void stopStub() {
    cdm.stop(0);
  }

  private void handle(HttpExchange exchange) throws IOException {
    String query = exchange.getRequestURI().getRawQuery();
    String key = exchange.getRequestMethod() + " " + exchange.getRequestURI().getPath()
        + (query == null ? "" : "?" + query);
    String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
    received.add(new Received(key, body));
    Map.Entry<Integer, String> response = responses.getOrDefault(key, Map.entry(404, ""));
    byte[] bytes = response.getValue().getBytes(StandardCharsets.UTF_8);
    exchange.getResponseHeaders().add("Content-Type", "application/json");
    exchange.sendResponseHeaders(response.getKey(), bytes.length == 0 ? -1 : bytes.length);
    if (bytes.length > 0) {
      exchange.getResponseBody().write(bytes);
    }
    exchange.close();
  }

  private void respond(String request, int status, String body) {
    responses.put(request, Map.entry(status, body));
  }

  private MockMvc mvc(String cdmBaseUrl) {
    CdmServiceClient client = new CdmServiceClient(cdmBaseUrl, 2000);
    return MockMvcBuilders.standaloneSetup(
        new AccountController(new AccountService(client)),
        new AccountUserController(new AccountUserService(client), people)).build();
  }

  private MockMvc mvc() {
    return mvc("http://127.0.0.1:" + cdm.getAddress().getPort());
  }

  @Test
  void listAccountsReturnsProjectionWithCdmRef() throws Exception {
    respond("GET /projections/accounts", 200,
        "[{\"id\":22214,\"displayName\":\"Test Account 20\",\"cdmRef\":\"cdm:party:22214\","
            + "\"servicingPartyRef\":\"cdm:party:traderx-nyc\",\"servicingPartyName\":\"TraderX NYC\"},"
            + "{\"id\":52355,\"displayName\":\"Big Corporate Fund\",\"cdmRef\":\"cdm:party:52355\"}]");

    // The servicing subsidiary passes through; an account without one keeps the 009 shape plus cdmRef.
    mvc().perform(get("/account/"))
        .andExpect(status().isOk())
        .andExpect(content().json(
            "[{\"id\":22214,\"displayName\":\"Test Account 20\",\"cdmRef\":\"cdm:party:22214\","
                + "\"servicingPartyRef\":\"cdm:party:traderx-nyc\",\"servicingPartyName\":\"TraderX NYC\"},"
                + "{\"id\":52355,\"displayName\":\"Big Corporate Fund\","
                + "\"cdmRef\":\"cdm:party:52355\"}]", JsonCompareMode.STRICT));
  }

  @Test
  void getAccountByIdKeepsThe404() throws Exception {
    respond("GET /projections/accounts/22214", 200,
        "{\"id\":22214,\"displayName\":\"Test Account 20\",\"cdmRef\":\"cdm:party:22214\"}");

    mvc().perform(get("/account/22214"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.id").value(22214))
        .andExpect(jsonPath("$.displayName").value("Test Account 20"))
        .andExpect(jsonPath("$.cdmRef").value("cdm:party:22214"));
    mvc().perform(get("/account/1"))
        .andExpect(status().isNotFound())
        .andExpect(content().string("Account with id 1 not found"));
  }

  @Test
  void createAccountGoesThroughCdmService() throws Exception {
    respond("POST /projections/accounts", 200,
        "{\"id\":65000,\"displayName\":\"New Fund\",\"cdmRef\":\"cdm:party:65000\"}");

    mvc().perform(post("/account/").contentType(MediaType.APPLICATION_JSON)
            .content("{\"displayName\":\"New Fund\"}"))
        .andExpect(status().isOk())
        .andExpect(content().json(
            "{\"id\":65000,\"displayName\":\"New Fund\",\"cdmRef\":\"cdm:party:65000\"}",
            JsonCompareMode.STRICT));

    assertThat(received).hasSize(1);
    assertThat(received.get(0).request()).isEqualTo("POST /projections/accounts");
    assertThat(received.get(0).body()).contains("\"displayName\":\"New Fund\"");
  }

  @Test
  void updateWithAnIdUpsertsThatAccountInCdm() throws Exception {
    respond("PUT /projections/accounts/22214", 200,
        "{\"id\":22214,\"displayName\":\"Renamed\",\"cdmRef\":\"cdm:party:22214\"}");

    mvc().perform(put("/account/").contentType(MediaType.APPLICATION_JSON)
            .content("{\"id\":22214,\"displayName\":\"Renamed\"}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.displayName").value("Renamed"));

    assertThat(received).extracting(Received::request).containsExactly("PUT /projections/accounts/22214");
  }

  @Test
  void accountUsersComeFromCdmWithTheOldFirstUserLookup() throws Exception {
    String users = "[{\"accountId\":22214,\"username\":\"user01\",\"cdmRef\":\"cdm:person:user01\"},"
        + "{\"accountId\":22214,\"username\":\"user03\",\"cdmRef\":\"cdm:person:user03\"}]";
    respond("GET /projections/accountusers", 200, users);
    respond("GET /projections/accountusers?accountId=22214", 200, users);
    respond("GET /projections/accountusers?accountId=1", 200, "[]");

    mvc().perform(get("/accountuser/"))
        .andExpect(status().isOk())
        .andExpect(content().json(users, JsonCompareMode.STRICT));
    mvc().perform(get("/accountuser/22214"))
        .andExpect(status().isOk())
        .andExpect(content().json(
            "{\"accountId\":22214,\"username\":\"user01\",\"cdmRef\":\"cdm:person:user01\"}",
            JsonCompareMode.STRICT));
    mvc().perform(get("/accountuser/1"))
        .andExpect(status().isNotFound())
        .andExpect(content().string("AccountUser with id 1 not found"));
  }

  @Test
  void addAccountUserValidatesThePersonThenWritesToCdm() throws Exception {
    when(people.validatePerson("user04")).thenReturn(true);
    respond("POST /projections/accountusers", 200,
        "{\"accountId\":22214,\"username\":\"user04\",\"cdmRef\":\"cdm:person:user04\"}");

    mvc().perform(post("/accountuser/").contentType(MediaType.APPLICATION_JSON)
            .content("{\"accountId\":22214,\"username\":\"user04\"}"))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.cdmRef").value("cdm:person:user04"));

    assertThat(received).extracting(Received::request)
        .containsExactly("POST /projections/accountusers");
    assertThat(received.get(0).body()).contains("\"accountId\":22214", "\"username\":\"user04\"");
  }

  @Test
  void addAccountUserToAnUnknownAccountIs404WithTheOldMessage() throws Exception {
    when(people.validatePerson("user04")).thenReturn(true);
    // The stub answers 404 for POST /projections/accountusers (unknown account).

    mvc().perform(post("/accountuser/").contentType(MediaType.APPLICATION_JSON)
            .content("{\"accountId\":99999,\"username\":\"user04\"}"))
        .andExpect(status().isNotFound())
        .andExpect(content().string("Account with id 99999 not found"));
    mvc().perform(put("/accountuser/").contentType(MediaType.APPLICATION_JSON)
            .content("{\"username\":\"user04\"}"))
        .andExpect(status().isNotFound())
        .andExpect(content().string("Account with id null not found"));
  }

  @Test
  void returnsServiceUnavailableWhenCdmDown() throws Exception {
    int closedPort;
    try (ServerSocket socket = new ServerSocket(0)) {
      closedPort = socket.getLocalPort();
    }
    when(people.validatePerson("user04")).thenReturn(true);
    MockMvc down = mvc("http://127.0.0.1:" + closedPort);

    down.perform(get("/account/")).andExpect(status().isServiceUnavailable());
    down.perform(get("/account/22214")).andExpect(status().isServiceUnavailable());
    down.perform(post("/account/").contentType(MediaType.APPLICATION_JSON)
        .content("{\"displayName\":\"x\"}")).andExpect(status().isServiceUnavailable());
    down.perform(put("/account/").contentType(MediaType.APPLICATION_JSON)
        .content("{\"id\":22214,\"displayName\":\"x\"}")).andExpect(status().isServiceUnavailable());
    down.perform(get("/accountuser/")).andExpect(status().isServiceUnavailable());
    down.perform(get("/accountuser/22214")).andExpect(status().isServiceUnavailable());
    down.perform(post("/accountuser/").contentType(MediaType.APPLICATION_JSON)
        .content("{\"accountId\":22214,\"username\":\"user04\"}"))
        .andExpect(status().isServiceUnavailable());
    down.perform(put("/accountuser/").contentType(MediaType.APPLICATION_JSON)
        .content("{\"accountId\":22214,\"username\":\"user04\"}"))
        .andExpect(status().isServiceUnavailable());
  }

  @Test
  void badRequestFromCdmServiceIsReturnedAs400() throws Exception {
    String tooLong = "x".repeat(51);
    respond("POST /projections/accounts", 400, "displayName must be at most 50 characters");
    respond("PUT /projections/accounts/22214", 400, "displayName must be at most 50 characters");
    respond("POST /projections/accountusers", 400, "username must be at most 15 characters");
    when(people.validatePerson("user04")).thenReturn(true);

    mvc().perform(post("/account/").contentType(MediaType.APPLICATION_JSON)
            .content("{\"displayName\":\"" + tooLong + "\"}"))
        .andExpect(status().isBadRequest())
        .andExpect(content().string("displayName must be at most 50 characters"));
    mvc().perform(put("/account/").contentType(MediaType.APPLICATION_JSON)
            .content("{\"id\":22214,\"displayName\":\"" + tooLong + "\"}"))
        .andExpect(status().isBadRequest());
    mvc().perform(put("/accountuser/").contentType(MediaType.APPLICATION_JSON)
            .content("{\"accountId\":22214,\"username\":\"user04\"}"))
        .andExpect(status().isBadRequest())
        .andExpect(content().string("username must be at most 15 characters"));
  }

  @Test
  void conflictFromCdmServiceIsReturnedAs409() throws Exception {
    respond("POST /projections/accounts", 409, "No free account id after 20 values of accounts_seq");

    mvc().perform(post("/account/").contentType(MediaType.APPLICATION_JSON)
            .content("{\"displayName\":\"x\"}"))
        .andExpect(status().isConflict());
  }

  @Test
  void returnsServiceUnavailableWhenCdmIsNotReady() throws Exception {
    respond("GET /projections/accounts", 503, "CDM party master is not ready");
    respond("GET /projections/accounts/22214", 503, "CDM party master is not ready");

    mvc().perform(get("/account/")).andExpect(status().isServiceUnavailable());
    mvc().perform(get("/account/22214")).andExpect(status().isServiceUnavailable());
  }
}
