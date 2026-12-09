using Microsoft.OpenApi.Models;
using PeopleService.WebApi.Directory;

var builder = WebApplication.CreateBuilder(args);
var configuredPort = Environment.GetEnvironmentVariable("PEOPLE_SERVICE_PORT") ?? "18089";
builder.WebHost.UseUrls($"http://0.0.0.0:{configuredPort}");

builder.Services.AddControllers(options => options.Filters.Add<CdmServiceUnavailableFilter>());
builder.Services.AddEndpointsApiExplorer();
builder.Services.AddSwaggerGen(c =>
{
    c.SwaggerDoc("v1", new OpenApiInfo { Title = "PeopleService.WebApi", Version = "v1" });
});

// The directory is a projection of the CDM person master (state 017): cdm-service is the single
// authority for persons. CDM_SERVICE_URL / CDM_SERVICE_TIMEOUT_MS are read when the client is
// created, so configuration from any source (environment, settings, tests) applies.
builder.Services.AddHttpClient<IDirectoryService, CdmDirectoryService>(CdmDirectoryService.HttpClientName, (services, client) =>
{
    var configuration = services.GetRequiredService<IConfiguration>();
    var baseUrl = configuration["CDM_SERVICE_URL"];
    if (string.IsNullOrWhiteSpace(baseUrl))
    {
        baseUrl = CdmDirectoryService.DefaultBaseUrl;
    }

    client.BaseAddress = new Uri(baseUrl.TrimEnd('/') + "/");
    client.Timeout = TimeSpan.FromMilliseconds(
        int.TryParse(configuration["CDM_SERVICE_TIMEOUT_MS"], out var timeoutMs) && timeoutMs > 0
            ? timeoutMs
            : CdmDirectoryService.DefaultTimeoutMs);
});

var corsAllowedOrigins = (Environment.GetEnvironmentVariable("CORS_ALLOWED_ORIGINS") ?? "*")
    .Split(',', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries);

builder.Services.AddCors(options =>
{
    options.AddPolicy("baseline-cors", policy =>
    {
        if (corsAllowedOrigins.Length == 0 || corsAllowedOrigins.Any(origin => origin == "*"))
        {
            policy.AllowAnyOrigin().AllowAnyMethod().AllowAnyHeader();
            return;
        }

        policy.WithOrigins(corsAllowedOrigins).AllowAnyMethod().AllowAnyHeader();
    });
});

var app = builder.Build();

app.UseSwagger();
app.UseSwaggerUI(c => c.SwaggerEndpoint("/swagger/v1/swagger.json", "PeopleService.WebApi v1"));

app.UseCors("baseline-cors");
app.UseAuthorization();
app.MapControllers();

app.Logger.LogInformation("[ready] people-service-specfirst listening on :{Port}", configuredPort);
app.Run();

/// <summary>Visible to the test project's WebApplicationFactory.</summary>
public partial class Program;
