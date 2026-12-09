using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using PeopleService.WebApi.Directory;

namespace PeopleService.Tests;

/// <summary>people-service in memory, with its cdm-service HTTP client sent to a stub (or, with
/// no stub, to <c>CDM_SERVICE_URL</c> for real).</summary>
public sealed class PeopleApiFactory(StubCdmService? stub, string? cdmServiceUrl = null)
    : WebApplicationFactory<Program>
{
    protected override void ConfigureWebHost(IWebHostBuilder builder)
    {
        if (cdmServiceUrl is not null)
        {
            builder.UseSetting("CDM_SERVICE_URL", cdmServiceUrl);
        }

        if (stub is not null)
        {
            builder.ConfigureTestServices(services =>
                services.AddHttpClient(CdmDirectoryService.HttpClientName)
                    .ConfigurePrimaryHttpMessageHandler(() => stub));
        }
    }
}
