package finos.traderx.tradeservice.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

import finos.traderx.messaging.Publisher;
import finos.traderx.tradeservice.model.TradeOrder;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestTemplate;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

class TradeOrderOrderIdPassThroughTest {
  private Publisher<TradeOrder> publisher;
  private TradeOrderController controller;
  private MockRestServiceServer server;

  @BeforeEach
  @SuppressWarnings("unchecked")
  void setUp() {
    publisher = mock(Publisher.class);
    controller = new TradeOrderController(publisher);
    ReflectionTestUtils.setField(controller, "referenceDataServiceAddress", "http://ref");
    ReflectionTestUtils.setField(controller, "accountServiceAddress", "http://acct");
    ReflectionTestUtils.setField(controller, "priceServiceAddress", "http://price");
    RestTemplate restTemplate = (RestTemplate) ReflectionTestUtils.getField(controller, "restTemplate");
    server = MockRestServiceServer.bindTo(restTemplate).build();
    server.expect(requestTo("http://ref/stocks/IBM")).andRespond(withSuccess("{\"ticker\":\"IBM\"}", MediaType.APPLICATION_JSON));
    server.expect(requestTo("http://acct/account/22214")).andRespond(withSuccess("{\"id\":22214}", MediaType.APPLICATION_JSON));
    server.expect(requestTo("http://price/prices/IBM")).andRespond(withSuccess("{\"ticker\":\"IBM\",\"price\":187.25}", MediaType.APPLICATION_JSON));
  }

  @Test
  void orderIdFromMatcherIsPassedThroughToTradesTopic() throws Exception {
    TradeOrder order = JsonMapper.builder().build().readValue(
        "{\"security\":\"IBM\",\"quantity\":100,\"accountId\":22214,\"side\":\"Buy\",\"orderId\":\"ord-013-0042\"}",
        TradeOrder.class);
    assertEquals("ord-013-0042", order.getOrderId());

    controller.createTradeOrder(order);

    ArgumentCaptor<TradeOrder> published = ArgumentCaptor.forClass(TradeOrder.class);
    verify(publisher).publish(eq("/trades"), published.capture());
    assertEquals("ord-013-0042", published.getValue().getOrderId());
    JsonNode json = JsonMapper.builder().build().valueToTree(published.getValue());
    assertEquals("ord-013-0042", json.get("orderId").asString());
    server.verify();
  }

  @Test
  void directTradeWithoutOrderIdStillPublishesUnchanged() throws Exception {
    TradeOrder order = JsonMapper.builder().build().readValue(
        "{\"security\":\"IBM\",\"quantity\":100,\"accountId\":22214,\"side\":\"Buy\"}", TradeOrder.class);

    controller.createTradeOrder(order);

    ArgumentCaptor<TradeOrder> published = ArgumentCaptor.forClass(TradeOrder.class);
    verify(publisher).publish(eq("/trades"), published.capture());
    assertNull(published.getValue().getOrderId());
    JsonNode json = JsonMapper.builder()
        .changeDefaultPropertyInclusion(v -> v.withValueInclusion(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL))
        .build().valueToTree(published.getValue());
    assertFalse(json.has("orderId"));
    server.verify();
  }
}
