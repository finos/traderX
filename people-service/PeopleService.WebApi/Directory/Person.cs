namespace PeopleService.WebApi.Directory;

public sealed class Person
{
    public string LogonId { get; init; } = "";
    public string FullName { get; init; } = "";
    public string Email { get; init; } = "";
    public string EmployeeId { get; init; } = "";
    public string Department { get; init; } = "";
    public string PhotoUrl { get; init; } = "";

    /// <summary>The CDM person this entry projects (<c>cdm:person:&lt;logonId&gt;</c>); optional.</summary>
    public string? CdmRef { get; init; }
}
