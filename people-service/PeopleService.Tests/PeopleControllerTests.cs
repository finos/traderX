using System.Net;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.Extensions.DependencyInjection;
using PeopleService.WebApi.Directory;

namespace PeopleService.Tests;

public sealed class PeopleControllerTests
{
    private const string Alice = """
        {"logonId":"user01","fullName":"Alice Johnson","email":"alice.johnson@example.com",
         "employeeId":"E0001","department":"HR","photoUrl":"https://example.com/photos/user01.jpg",
         "cdmRef":"cdm:person:user01"}
        """;

    private const string Bob = """
        {"logonId":"user02","fullName":"Bob Smith","email":"bob.smith@example.com",
         "employeeId":"E0002","department":"Finance","photoUrl":"https://example.com/photos/user02.jpg",
         "cdmRef":"cdm:person:user02"}
        """;

    private const string Carol = """
        {"logonId":"user03","fullName":"Carol Brown","email":"carol.brown@example.com",
         "employeeId":"E0003","department":"IT","photoUrl":"https://example.com/photos/user03.jpg",
         "cdmRef":"cdm:person:user03"}
        """;

    private readonly StubCdmService _cdm = new();

    private HttpClient Client() => new PeopleApiFactory(_cdm).CreateClient();

    private static async Task<JsonNode> Body(HttpResponseMessage response) =>
        JsonNode.Parse(await response.Content.ReadAsStringAsync())!;

    [Fact]
    public async Task GetPerson_ReturnsCdmRef()
    {
        _cdm.Respond = req => req.RequestUri!.AbsolutePath == "/projections/people/user01"
            ? StubCdmService.Json(Alice)
            : new HttpResponseMessage(HttpStatusCode.NotFound);

        var response = await Client().GetAsync("/People/GetPerson?LogonId=user01");

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var body = (JsonObject)await Body(response);
        // Every 009 field, same camelCase names, plus the optional cdmRef.
        Assert.Equal(
            ["logonId", "fullName", "email", "employeeId", "department", "photoUrl", "cdmRef"],
            body.Select(p => p.Key).ToArray());
        Assert.True(JsonNode.DeepEquals(JsonNode.Parse(Alice), body));
        Assert.Equal("cdm:person:user01", (string?)body["cdmRef"]);
    }

    [Fact]
    public async Task GetPerson_ByEmployeeIdAsksCdmServiceForThatEmployee()
    {
        _cdm.Respond = req => req.RequestUri!.Query == "?employeeId=E0002"
            ? StubCdmService.Json($"[{Bob}]")
            : StubCdmService.Json("[]");

        var found = await Client().GetAsync("/People/GetPerson?EmployeeId=E0002");
        var missing = await Client().GetAsync("/People/GetPerson?EmployeeId=E9999");

        Assert.Equal(HttpStatusCode.OK, found.StatusCode);
        Assert.Equal("user02", (string?)(await Body(found))["logonId"]);
        Assert.Equal(HttpStatusCode.NotFound, missing.StatusCode);
        Assert.All(_cdm.Requests, uri => Assert.Equal("/projections/people", uri.AbsolutePath));
    }

    [Fact]
    public async Task GetPerson_UnknownOrIdentifierOnlyPersonIs404()
    {
        // cdm-service answers 404 for unknown and for identifier-only persons (Ruling R20).
        var response = await Client().GetAsync("/People/GetPerson?LogonId=adhoc1");

        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
        Assert.Equal(new Uri("http://cdm-service:18120/projections/people/adhoc1"), Assert.Single(_cdm.Requests));
    }

    [Fact]
    public async Task GetPerson_LogonIdIsEscapedInThePath()
    {
        await Client().GetAsync("/People/GetPerson?LogonId=" + Uri.EscapeDataString("a/b c"));

        Assert.Equal("/projections/people/a%2Fb%20c", Assert.Single(_cdm.Requests).AbsolutePath);
    }

    [Fact]
    public async Task GetPerson_WithoutAnIdIs400WithoutCallingCdm()
    {
        var response = await Client().GetAsync("/People/GetPerson");

        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        Assert.Equal("Either LogonId or EmployeeId must be provided.", await response.Content.ReadAsStringAsync());
        Assert.Empty(_cdm.Requests);
    }

    [Fact]
    public async Task GetMatchingPeople_SearchesInCdmServiceAndAppliesTake()
    {
        _cdm.Respond = req => req.RequestUri!.Query == "?search=user0"
            ? StubCdmService.Json($"[{Alice},{Bob},{Carol}]")
            : StubCdmService.Json("[]");

        var response = await Client().GetAsync("/People/GetMatchingPeople?SearchText=user0&Take=2");

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var people = (JsonArray)(await Body(response))["people"]!;
        Assert.Equal(["user01", "user02"], people.Select(p => (string)p!["logonId"]!).ToArray());
        Assert.Equal("cdm:person:user02", (string?)people[1]!["cdmRef"]);

        var defaultTake = await Client().GetAsync("/People/GetMatchingPeople?SearchText=user0&Take=0");
        Assert.Equal(3, ((JsonArray)(await Body(defaultTake))["people"]!).Count);
    }

    [Fact]
    public async Task GetMatchingPeople_EscapesSearchTextAndIs404WithoutMatches()
    {
        _cdm.Respond = _ => StubCdmService.Json("[]");

        var response = await Client().GetAsync("/People/GetMatchingPeople?SearchText=" + Uri.EscapeDataString("Al & B"));

        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
        Assert.Equal("?search=Al%20%26%20B", Assert.Single(_cdm.Requests).Query);
    }

    [Fact]
    public async Task GetMatchingPeople_ValidationIsUnchanged()
    {
        var missing = await Client().GetAsync("/People/GetMatchingPeople");
        var tooShort = await Client().GetAsync("/People/GetMatchingPeople?SearchText=ab");

        Assert.Equal(HttpStatusCode.BadRequest, missing.StatusCode);
        Assert.Equal("SearchText must be provided.", await missing.Content.ReadAsStringAsync());
        Assert.Equal(HttpStatusCode.BadRequest, tooShort.StatusCode);
        Assert.Equal("SearchText must be at least 3 characters long.", await tooShort.Content.ReadAsStringAsync());
        Assert.Empty(_cdm.Requests);
    }

    [Fact]
    public async Task ValidatePerson_IsOkForADirectoryPersonAnd404Otherwise()
    {
        _cdm.Respond = req => req.RequestUri!.AbsolutePath == "/projections/people/user01"
            ? StubCdmService.Json(Alice)
            : new HttpResponseMessage(HttpStatusCode.NotFound);

        Assert.Equal(HttpStatusCode.OK, (await Client().GetAsync("/People/ValidatePerson?LogonId=user01")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await Client().GetAsync("/People/ValidatePerson?LogonId=nobody99")).StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, (await Client().GetAsync("/People/ValidatePerson")).StatusCode);
    }

    public static TheoryData<string> DirectoryCalls => new()
    {
        "/People/GetPerson?LogonId=user01",
        "/People/GetPerson?EmployeeId=E0001",
        "/People/GetMatchingPeople?SearchText=user",
        "/People/ValidatePerson?LogonId=user01",
    };

    [Theory]
    [MemberData(nameof(DirectoryCalls))]
    public async Task ReturnsServiceUnavailableWhenCdmDown(string path)
    {
        _cdm.Respond = _ => throw new HttpRequestException("Connection refused");

        var response = await Client().GetAsync(path);

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
    }

    [Theory]
    [MemberData(nameof(DirectoryCalls))]
    public async Task ReturnsServiceUnavailableWhenCdmIsNotReady(string path)
    {
        _cdm.Respond = _ => new HttpResponseMessage(HttpStatusCode.ServiceUnavailable);

        var response = await Client().GetAsync(path);

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
    }

    [Fact]
    public async Task ReturnsServiceUnavailableWhenCdmServiceIsUnreachable()
    {
        // No stub: the real handler, pointed at a closed port.
        using var factory = new PeopleApiFactory(stub: null, cdmServiceUrl: "http://127.0.0.1:9");

        var response = await factory.CreateClient().GetAsync("/People/GetPerson?LogonId=user01");

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
    }

    [Fact]
    public async Task ReturnsServiceUnavailableWhenCdmAnswersGarbage()
    {
        _cdm.Respond = _ => StubCdmService.Json("<html>");

        var response = await Client().GetAsync("/People/GetPerson?LogonId=user01");

        Assert.Equal(HttpStatusCode.ServiceUnavailable, response.StatusCode);
    }

    [Fact]
    public void CdmServiceUrlDefaultsToTheComposeServiceAndCanBeOverridden()
    {
        using var defaults = new PeopleApiFactory(stub: null);
        using var overridden = new PeopleApiFactory(stub: null, cdmServiceUrl: "http://localhost:28120");

        Assert.Equal(new Uri("http://cdm-service:18120/"), BaseAddress(defaults));
        Assert.Equal(new Uri("http://localhost:28120/"), BaseAddress(overridden));
    }

    private static Uri? BaseAddress(PeopleApiFactory factory) =>
        factory.Services.GetRequiredService<IHttpClientFactory>()
            .CreateClient(CdmDirectoryService.HttpClientName).BaseAddress;
}
