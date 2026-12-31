using System.Collections.Concurrent;
using System.Net;
using System.Text;

namespace PeopleService.Tests;

/// <summary>Stands in for cdm-service: answers each request with <see cref="Respond"/>.</summary>
public sealed class StubCdmService : HttpMessageHandler
{
    public Func<HttpRequestMessage, HttpResponseMessage> Respond { get; set; } =
        _ => new HttpResponseMessage(HttpStatusCode.NotFound);

    public ConcurrentQueue<Uri> Requests { get; } = new();

    public static HttpResponseMessage Json(string json, HttpStatusCode status = HttpStatusCode.OK) =>
        new(status) { Content = new StringContent(json, Encoding.UTF8, "application/json") };

    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        Requests.Enqueue(request.RequestUri!);
        return Task.FromResult(Respond(request));
    }
}
