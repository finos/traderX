namespace PeopleService.WebApi.Directory;

/// <summary>cdm-service (the person authority) is unreachable, not ready, or answered with an
/// error; the directory answers 503.</summary>
public sealed class CdmServiceUnavailableException(string message, Exception? inner = null)
    : Exception(message, inner);
